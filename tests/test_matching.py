import copy
import json
from argparse import Namespace
from datetime import date
from pathlib import Path
from unittest import mock

import pytest

import run_match
from policy_matching import (
    format_report,
    masked_text_index,
    match_case,
    normalize_case,
    package_for_case,
)
from policy_matching.adapters import InvalidInputError, clean_name, document_key, quote_in_text
from policy_matching.rules import is_investigation
from policy_matching.matching import match_quality
from policy_matching.text_utils import add_months, parse_date, parse_duration, waiting_period_end

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "sample_data"
PACKAGES = DATA / "sprint2_package_matching_output.json"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


CLAUSES = load(DATA / "policy_clauses.json")
CONTEXT = load(DATA / "case_context.json")
MASKED = masked_text_index(load(DATA / "masked_text.json"))
PACKAGE_ROWS = load(PACKAGES)


def case(case_id):
    patient = normalize_case(load(DATA / "sprint1_cases" / f"{case_id}.json"))
    patient["case_context"] = copy.deepcopy(CONTEXT.get(case_id, {}))
    return patient


def run(case_id, clauses=CLAUSES, masked=MASKED, package=True):
    patient = case(case_id)
    row = package_for_case(PACKAGE_ROWS, case_id) if package else None
    return match_case(patient, clauses, masked, row)


def finding(result, name_part):
    return next(f for f in result["findings"] if name_part in f["name"].lower())


def missing_items(result):
    return {m["item"] for m in result["missing_evidence"]}


# ---------- adapters ----------


def test_sprint1_case_is_normalised_and_deduplicated():
    patient = case("SP-02-001")
    assert patient["case_id"] == "SP-02-001"
    assert patient["admission_date"] == "2024-11-05"
    procedures = [f for f in patient["findings"] if f["type"] == "procedure"]
    names = [f["name"] for f in procedures]
    assert "RIGHT EYE Phacoemulsification with Foldable Hydrophobic Acrylic IOL" in names
    assert len(names) == 2  # the coded and uncoded duplicates were merged
    phaco = procedures[0]
    assert phaco["event_date"] == "2024-11-09"
    assert {e["file_name"] for e in phaco["evidence"]} == {"P01_Discharge_Summary.pdf", "P01_OT_Notes.png"}
    assert len(patient["documents"]) == 4


def test_clinical_facts_format_keeps_page_citations():
    patient = case("P01-DEMO-001")
    assert patient["case_id"] == "P01-DEMO-001"
    kinds = [f["type"] for f in patient["findings"]]
    assert kinds == ["diagnosis", "finding", "finding"]
    first = patient["findings"][0]["evidence"][0]
    assert (first["file_name"], first["page_number"]) == ("MRI_Report.pdf", 2)
    assert (first["citation_id"], first["document_id"]) == ("C-001", "DOC-101")
    assert first["page_url"] == "/api/documents/DOC-101/pages/2/"
    assert first["regions"][0]["x"] == 0.12
    assert len(patient["documents"]) == 4


def test_helpers_for_names_and_files():
    assert clean_name("Hernia Repair - Open (SG050A)") == "Hernia Repair - Open"
    assert clean_name("  Acute   Appendicitis ") == "Acute Appendicitis"
    assert document_key("P03_OT_Notes_1_.png") == "p03_ot_notes.png"
    assert quote_in_text("Acute Appendicitis", "Diagnosis: ACUTE appendicitis noted")
    assert not quote_in_text("Acute Appendicitis", "something else")
    assert not quote_in_text("", "anything")


def test_masked_index_and_package_lookup():
    assert "p01_ot_notes.png" in MASKED
    assert package_for_case(PACKAGE_ROWS, "SP-02-003")["package_match"]["selected_package_code"] == "SG017"
    assert package_for_case(PACKAGE_ROWS, "NOPE") is None


# ---------- per-finding results on the real synthetic cases ----------


def test_waiting_period_conflict_covers_diagnosis_and_procedure():
    result = run("SP-02-001")
    assert result["overall_status"] == "CONFLICT_FOUND"
    assert finding(result, "cataract")["status"] == "CONFLICT"
    assert finding(result, "phacoemulsification")["status"] == "CONFLICT"
    assert "2025-12-01" in " ".join(finding(result, "cataract")["reasons"])


def test_waiting_period_passes_when_policy_is_old_enough():
    patient = case("SP-02-001")
    patient["case_context"]["policy_start_date"] = "2020-01-01"
    result = match_case(patient, CLAUSES, MASKED)
    assert finding(result, "cataract")["status"] == "SUPPORTED"


def test_fracture_is_not_mistaken_for_a_test():
    """'fracture' contains 'ct'; only whole words may count as investigations."""
    assert not is_investigation("ORIF Intertrochanteric Fracture with Dynamic Hip Screw")
    assert is_investigation("Chest X-ray")
    assert is_investigation("OCULAR BIOMETRY / A-SCAN")
    assert is_investigation("complete blood count (CBC) laboratory test")
    result = run("SP-02-005")
    assert finding(result, "orif")["status"] == "SUPPORTED"
    assert finding(result, "orif")["basis"] == "specific"


def test_general_inpatient_basis_and_investigation_skipped():
    result = run("SP-02-003")
    assert finding(result, "appendicitis")["basis"] == "general_inpatient"
    biometry = finding(run("SP-02-001"), "biometry")
    assert biometry["status"] == "INVESTIGATION_SKIPPED"


def test_exclusion_with_exception_needs_review_with_page_citation():
    result = run("P01-DEMO-001")
    disc = finding(result, "disc herniation")
    assert disc["status"] == "NEEDS_REVIEW"
    assert disc["evidence"][0]["page_number"] == 2
    assert disc["fact_id"] == "F-001"
    assert disc["evidence_strength"] == "SINGLE_SOURCE"
    assert result["overall_status"] == "NEEDS_REVIEW"


def test_plain_exclusion_is_a_conflict():
    patient = case("SP-02-002")
    patient["findings"][0]["name"] = "Infertility"
    result = match_case(patient, CLAUSES)
    assert finding(result, "infertility")["status"] == "CONFLICT"


def test_clinical_findings_are_supporting_only_and_corroborated():
    result = run("P01-DEMO-001")
    impingement = finding(result, "nerve root")
    assert impingement["status"] == "SUPPORTING_ONLY"
    assert impingement["evidence_strength"] == "CORROBORATED"


def test_no_policy_match_for_unlisted_diagnosis_without_a_stay():
    patient = case("SP-02-001")
    patient["admission_date"] = patient["discharge_date"] = None
    patient["findings"][0]["name"] = "Migraine"
    result = match_case(patient, CLAUSES)
    assert finding(result, "migraine")["status"] == "NO_POLICY_MATCH"
    assert result["overall_status"] == "NEEDS_REVIEW"


def test_pre_existing_condition_uses_pre_existing_waiting_period():
    patient = case("SP-02-005")
    patient["case_context"]["pre_existing_conditions"] = ["intertrochanteric fracture"]
    patient["case_context"]["policy_start_date"] = "2023-01-01"  # < 36 months before admission
    result = match_case(patient, CLAUSES)
    assert finding(result, "femur")["status"] == "CONFLICT"


# ---------- missing evidence, mismatches, package ----------


def test_missing_evidence_from_policy_and_sprint2_package():
    result = run("SP-02-001")
    items = missing_items(result)
    assert "hospital bill" in items
    assert "Patient photograph" in items  # carried over from Sprint 2
    assert "investigation report" not in items  # lab/biometry files count
    assert "discharge summary" not in items
    assert result["package"]["package_code"] == "SE020"


def test_case_without_context_reports_missing_inputs():
    result = run("SP-02-003")
    items = missing_items(result)
    assert {"policy start date", "pre-authorization reference", "pre-existing condition history"} <= items
    assert result["overall_status"] == "EVIDENCE_INCOMPLETE"


def test_supports_coverage_when_nothing_is_missing():
    patient = case("SP-02-004")
    patient["documents"].append("P04_Hospital_Bill.pdf")
    result = match_case(patient, CLAUSES, MASKED, None)
    assert result["overall_status"] == "SUPPORTS_COVERAGE"
    assert result["missing_evidence"] == [] and result["mismatches"] == []


def test_unmatched_package_is_reported_as_missing_evidence():
    row = {"case_id": "X", "package_match": {"status": "AMBIGUOUS"}, "completeness": {"status": "INCOMPLETE"}}
    result = match_case(case("SP-02-004"), CLAUSES, None, row)
    assert "package match" in missing_items(result)


def test_unverifiable_quote_is_a_mismatch():
    patient = case("SP-02-004")
    patient["findings"][0]["evidence"][0]["quote"] = "completely different words here"
    result = match_case(patient, CLAUSES, MASKED)
    assert any("not found in the masked text" in m["detail"] for m in result["mismatches"])
    assert result["overall_status"] == "NEEDS_REVIEW"


def test_date_mismatches():
    patient = case("SP-02-004")
    patient["findings"][-1]["event_date"] = "2025-01-01"
    result = match_case(patient, CLAUSES)
    assert any("outside the stay" in m["detail"] for m in result["mismatches"])

    patient = case("SP-02-004")
    patient["discharge_date"] = "2024-08-01"
    result = match_case(patient, CLAUSES)
    assert any(m["item"] == "stay dates" for m in result["mismatches"])


def test_masked_text_is_optional():
    result = run("SP-02-004", masked=None)
    assert all(e["verified"] is None for f in result["findings"] for e in f["evidence"])


# ---------- overall status guards ----------


def test_unapproved_clauses_are_never_used():
    result = run("SP-02-001")
    assert result["unapproved_clauses_ignored"] == 1
    used = {c["clause_id"] for f in result["findings"] for c in f["clauses"]}
    assert "C-014" not in used


def test_no_approved_clauses_and_no_diagnosis():
    assert run("SP-02-004", clauses=[])["overall_status"] == "NO_APPROVED_POLICY_CLAUSES"
    patient = case("SP-02-004")
    patient["findings"] = [f for f in patient["findings"] if f["type"] != "diagnosis"]
    result = match_case(patient, CLAUSES)
    assert result["overall_status"] == "INSUFFICIENT_PATIENT_EVIDENCE"
    assert "diagnosis" in missing_items(result)


def test_finding_without_any_evidence_is_flagged():
    patient = case("SP-02-004")
    patient["findings"][0]["evidence"] = []
    result = match_case(patient, CLAUSES)
    assert any(item.startswith("source text for") for item in missing_items(result))
    assert result["findings"][0]["evidence_strength"] == "NO_EVIDENCE"


def test_report_text():
    text = format_report(run("SP-02-001"))
    assert "CONFLICT_FOUND" in text
    assert "policy p.11" in text
    assert "Sprint 2 package: SE020" in text
    assert "P01_Discharge_Summary.pdf (verified)" in text
    assert "Decision support only" in text


# ---------- command line / live loader ----------


def test_runner_processes_a_folder():
    args = Namespace(
        patient=str(DATA / "sprint1_cases"),
        clauses=str(DATA / "policy_clauses.json"),
        context=str(DATA / "case_context.json"),
        masked=str(DATA / "masked_text.json"),
        package=str(PACKAGES),
    )
    results = run_match.run(args)
    statuses = {r["case_id"]: r["overall_status"] for r in results}
    assert statuses["SP-02-001"] == "CONFLICT_FOUND"
    assert statuses["P01-DEMO-001"] == "NEEDS_REVIEW"
    assert len(results) == 6


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *args):
        return json.dumps(self.payload).encode()


def test_api_loader_reads_every_page(monkeypatch):
    monkeypatch.setenv("RFI_API_KEY", "key")
    pages = [
        {"results": [{"clause_id": "A"}], "pages": 2},
        {"results": [{"clause_id": "B"}], "pages": 2},
    ]
    seen = []

    def fake_urlopen(request, timeout):
        seen.append(request)
        return FakeResponse(pages[len(seen) - 1])

    with mock.patch("urllib.request.urlopen", fake_urlopen):
        clauses = run_match.load_clauses_from_api(
            "http://x", "Insurer", "Product", applicable_date="2024-11-05"
        )
    assert [c["clause_id"] for c in clauses] == ["A", "B"]
    assert "applicable_date=2024-11-05" in seen[0].full_url and "page=2" in seen[1].full_url
    assert seen[0].get_header("X-api-key") == "key"


# ---------- issue 1: negation in coverage clauses ----------


def clause(clause_id, category, text, attributes=None, status="APPROVED"):
    return {
        "clause_id": clause_id,
        "clause_number": clause_id,
        "primary_category": category,
        "review_status": status,
        "exact_text": text,
        "normalized_text": text,
        "page_start": 1,
        "page_end": 1,
        "attributes": attributes or {},
    }


def appendicitis_case():
    return case("SP-02-003")


def test_negated_general_inpatient_clause_is_not_coverage():
    denied = [clause("N-1", "COVERAGE", "The Company will not pay for in-patient hospitalisation expenses.")]
    result = match_case(appendicitis_case(), denied)
    assert finding(result, "appendicitis")["status"] == "NO_POLICY_MATCH"


def test_general_inpatient_clause_with_team1_negations_is_not_coverage():
    marked = [
        clause("N-2", "COVERAGE", "In-patient hospitalisation is payable.", {"negations": ["not payable"]})
    ]
    result = match_case(appendicitis_case(), marked)
    assert finding(result, "appendicitis")["status"] == "NO_POLICY_MATCH"


def test_negated_specific_coverage_goes_to_review():
    clauses = [clause("N-3", "COVERAGE", "Appendicitis surgery is not covered during the first year.")]
    result = match_case(appendicitis_case(), clauses)
    assert finding(result, "appendicitis")["status"] == "NEEDS_REVIEW"


def test_plain_coverage_clause_still_supports():
    clauses = [clause("P-1", "COVERAGE", "In-patient hospitalisation for illness is payable.")]
    result = match_case(appendicitis_case(), clauses)
    assert finding(result, "appendicitis")["status"] == "SUPPORTED"


def test_team1_exceptions_attribute_makes_an_exclusion_a_review():
    clauses = [
        clause("E-1", "EXCLUSION", "Appendicitis treatment is excluded.", {"exceptions": ["emergency"]})
    ]
    result = match_case(appendicitis_case(), clauses)
    assert finding(result, "appendicitis")["status"] == "NEEDS_REVIEW"


# ---------- issue 2: false-positive keyword matches ----------


def test_match_quality_grades():
    assert match_quality("Right Inguinal Hernia", "Surgical repair of a hernia is covered.") == "strong"
    assert match_quality("Cataract", "Cataract treatment waits 24 months.") == "strong"
    assert match_quality("Right Inguinal Hernia", "Hiatus hernia is excluded.") == "weak"  # other variant
    assert (
        match_quality("Right Inguinal Hernia", "Hiatus hernia is excluded. Inguinal hernia is covered.")
        == "strong"
    )
    assert match_quality("Kidney failure with septic shock and pneumonia", "Pneumonia is excluded.") == "weak"
    assert match_quality("Kidney failure with pneumonia", "Pneumonia is excluded.") == "strong"
    assert match_quality("Pneumonia", "Cataract treatment waits 24 months.") is None
    assert match_quality("Disc herniation", "Treatment of herniation is excluded.") == "strong"
    assert match_quality("Herniation", "Treatment of disc herniation is excluded.") == "weak"
    assert match_quality("", "anything") is None


def test_weak_exclusion_match_is_a_review_not_a_conflict():
    hiatus = [clause("W-1", "EXCLUSION", "Hiatus hernia is excluded.")]
    result = run("SP-02-002", clauses=hiatus + CLAUSES)
    hernia = finding(result, "inguinal hernia (indirect)")
    assert hernia["status"] == "NEEDS_REVIEW"
    assert "more specific condition" in " ".join(hernia["reasons"])


def test_weak_coverage_match_is_not_used_as_support():
    only_hiatus = [clause("W-2", "COVERAGE", "Hiatus hernia repair is covered.")]
    patient = case("SP-02-002")
    patient["admission_date"] = patient["discharge_date"] = None  # no stay, so no general benefit either
    result = match_case(patient, only_hiatus)
    assert finding(result, "inguinal hernia (indirect)")["status"] == "NO_POLICY_MATCH"


def test_clause_references_say_how_they_matched():
    result = run("SP-02-004")
    matches = {c["match"] for f in result["findings"] for c in f["clauses"]}
    assert matches == {"strong", "general"}


# ---------- issue 3: exact waiting-period dates ----------


def test_durations_are_read_in_digits_words_and_fractions():
    assert parse_duration("24 months") == (24, "month")
    assert parse_duration("after thirty days of cover") == (30, "day")
    assert parse_duration("thirty-six (36) months") == (36, "month")
    assert parse_duration("twenty four months") == (24, "month")
    assert parse_duration("2 weeks") == (2, "week")
    assert parse_duration("1.5 years") == (1.5, "year")
    assert parse_duration("no period here") is None
    assert parse_duration("covered for years") is None


def test_waiting_period_end_is_exact():
    start = date(2025, 1, 31)
    assert waiting_period_end(start, "30 days") == date(2025, 3, 2)  # not "1 month"
    assert waiting_period_end(start, "2 weeks") == date(2025, 2, 14)
    assert waiting_period_end(start, "1 month") == date(2025, 2, 28)
    assert waiting_period_end(start, "2 years") == date(2027, 1, 31)
    assert waiting_period_end(start, "1.5 years") == date(2026, 7, 31)
    assert waiting_period_end(start, "1.5 months") == date(2025, 3, 17)
    assert waiting_period_end(start, "unclear") is None


def test_day_waiting_period_boundary_in_a_case():
    clauses = [
        clause("D-1", "COVERAGE", "In-patient hospitalisation for illness is payable."),
        clause("D-2", "WAITING_PERIOD", "Cholelithiasis is payable after 30 days.", {"duration": "30 days"}),
    ]
    patient = case("SP-02-004")
    patient["case_context"]["policy_start_date"] = "2024-01-01"  # the 30 days end on 2024-01-31
    patient["discharge_date"] = "2024-02-02"
    for item in patient["findings"]:
        item["event_date"] = None

    patient["admission_date"] = "2024-01-30"
    inside = match_case(patient, clauses)
    assert finding(inside, "cholelithiasis")["status"] == "CONFLICT"
    assert "2024-01-31" in " ".join(finding(inside, "cholelithiasis")["reasons"])

    patient["admission_date"] = "2024-01-31"
    assert finding(match_case(patient, clauses), "cholelithiasis")["status"] == "SUPPORTED"


def test_add_months_clamps_to_month_end():
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert add_months(date(2024, 11, 5), 24) == date(2026, 11, 5)
    assert parse_date("2024-11-05") == date(2024, 11, 5)
    assert parse_date("not a date") is None and parse_date(None) is None


# ---------- issue 4: tests are self-contained ----------


def test_sprint2_fixture_lives_inside_this_folder():
    assert PACKAGES.is_relative_to(ROOT)
    assert PACKAGES.exists()


# ---------- issue 5: quotes must match in order ----------


def test_quote_must_match_in_order():
    text = "Diagnosis at discharge was acute appendicitis with localized peritonitis on 14 March"
    assert quote_in_text("acute appendicitis with localized peritonitis", text)
    assert quote_in_text("acute appendicitis with localised peritonitis", text)  # one OCR/spelling change
    assert not quote_in_text("peritonitis localized with appendicitis acute", text)  # same words, wrong order
    assert not quote_in_text("acute peritonitis appendicitis localized with", text)
    assert not quote_in_text("completely unrelated sentence", text)
    assert not quote_in_text("acute appendicitis", "")


def test_scrambled_quote_is_reported_as_a_mismatch():
    patient = case("SP-02-004")
    original = patient["findings"][0]["evidence"][0]["quote"]
    patient["findings"][0]["evidence"][0]["quote"] = " ".join(reversed(original.split()))
    result = match_case(patient, CLAUSES, MASKED)
    assert any("not found in the masked text" in m["detail"] for m in result["mismatches"])


# ---------- issue 6: malformed input ----------


@pytest.mark.parametrize(
    "bad, message",
    [
        ([], "case must be a JSON object"),
        ({"diagnoses": "cataract"}, "case.diagnoses must be a list"),
        ({"diagnoses": ["cataract"]}, r"case.diagnoses\[0\] must be an object"),
        ({"diagnoses": [{"name": 5}]}, r"case.diagnoses\[0\].name must be text"),
        (
            {"diagnoses": [{"name": "x", "source_documents": "a.pdf"}]},
            "source_documents must be a list of text",
        ),
        ({"procedures": {"name": "x"}}, "case.procedures must be a list"),
        ({"admission_date": 20241105}, "case.admission_date must be text"),
        ({"clinical_facts": [{"name": "x", "citations": "c"}]}, "citations must be a list"),
        ({"clinical_facts": [{"name": "x", "citations": [1]}]}, r"citations\[0\] must be an object"),
        ({"case_context": [1]}, "case.case_context must be a JSON object"),
        ({"case_context": {"pre_existing_conditions": "none"}}, "pre_existing_conditions must be a list"),
        ({"case_context": {"documents": [1]}}, "documents must be a list of text"),
    ],
)
def test_malformed_cases_raise_a_clear_error(bad, message):
    with pytest.raises(InvalidInputError, match=message):
        normalize_case(bad)


def test_invalid_input_error_is_a_value_error_and_exported():
    assert issubclass(InvalidInputError, ValueError)
    import policy_matching

    assert policy_matching.InvalidInputError is InvalidInputError


def test_missing_or_null_parts_are_treated_as_empty():
    patient = normalize_case({"diagnoses": None, "procedures": None, "documents": None, "case_context": None})
    assert patient["findings"] == [] and patient["documents"] == [] and patient["case_context"] == {}
    result = match_case(patient, CLAUSES)
    assert result["overall_status"] == "INSUFFICIENT_PATIENT_EVIDENCE"


def test_bad_clause_lists_and_other_inputs_are_rejected():
    with pytest.raises(InvalidInputError, match="clauses must be a list"):
        match_case(case("SP-02-004"), {"clauses": []})
    with pytest.raises(InvalidInputError, match="clauses must be a list"):
        match_case(case("SP-02-004"), ["not a clause"])
    with pytest.raises(InvalidInputError, match="package output"):
        package_for_case({"case_id": "x"}, "x")
    with pytest.raises(InvalidInputError, match="masked output"):
        masked_text_index([1])
    with pytest.raises(InvalidInputError, match="documents"):
        masked_text_index({"documents": "x"})


def test_invalid_dates_are_reported_not_ignored():
    patient = case("SP-02-004")
    patient["admission_date"] = "05/11/2024"
    patient["case_context"]["policy_start_date"] = "garbage"
    result = match_case(patient, CLAUSES)
    details = " ".join(m["detail"] for m in result["mismatches"])
    assert "'05/11/2024' is not a valid date" in details and "'garbage' is not a valid date" in details
    assert result["overall_status"] != "SUPPORTS_COVERAGE"


def test_runner_reports_bad_files_without_a_traceback(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(SystemExit, match="Could not read"):
        run_match.read_json(broken)
    with pytest.raises(SystemExit, match="Could not read"):
        run_match.read_json(tmp_path / "missing.json")

    wrong = tmp_path / "wrong.json"
    wrong.write_text('{"diagnoses": "cataract"}', encoding="utf-8")
    args = Namespace(
        patient=str(wrong), clauses=str(DATA / "policy_clauses.json"), context=None, masked=None, package=None
    )
    with pytest.raises(InvalidInputError, match="case.diagnoses must be a list"):
        run_match.run(args)

    bad_context = tmp_path / "context.json"
    bad_context.write_text("[1]", encoding="utf-8")
    args.patient, args.context = str(DATA / "sprint1_cases" / "SP-02-004.json"), str(bad_context)
    with pytest.raises(InvalidInputError, match="context file"):
        run_match.run(args)
