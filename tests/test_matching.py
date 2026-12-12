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
from policy_matching.adapters import clean_name, document_key, quote_in_text
from policy_matching.rules import is_investigation
from policy_matching.text_utils import add_months, parse_date, parse_duration_months

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "sample_data"
PACKAGES = ROOT.parent / "sprint-2-team2" / "sprint2_package_matching_output.json"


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


def test_date_helpers():
    assert parse_duration_months("24 months") == 24
    assert parse_duration_months("3 years") == 36
    assert parse_duration_months("no number here") is None
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert add_months(date(2024, 11, 5), 24) == date(2026, 11, 5)
    assert parse_date("2024-11-05") == date(2024, 11, 5)
    assert parse_date("not a date") is None and parse_date(None) is None


def test_runner_gives_clear_errors(tmp_path):
    with pytest.raises(SystemExit, match="No case JSON files"):
        run_match.case_files(tmp_path)
    with mock.patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
        with pytest.raises(SystemExit, match="Could not read clauses"):
            run_match.load_clauses_from_api("http://x", "Insurer", "Product")


def test_output_evidence_keeps_citation_fields():
    result = run("P01-DEMO-001")
    impingement = finding(result, "nerve root")
    assert impingement["fact_id"] == "F-002"
    assert [e["citation_id"] for e in impingement["evidence"]] == ["C-002", "C-003", "C-004"]
    assert impingement["evidence"][1]["file_name"] == "Discharge_Summary.png"
    assert impingement["evidence"][1]["regions"][0]["x"] == 0.18
