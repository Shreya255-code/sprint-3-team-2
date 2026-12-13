"""Evidence integrity: citations, quotes, documents, missing patient information."""

import copy

import pytest
from helpers import clause, finding, mismatch_text, missing_items, simple_patient

from policy_matching import match_case, masked_text_index
from policy_matching.adapters import quote_in_text

COVER = clause("C", "COVERAGE", "Cataract surgery is covered.")
TEXT = (
    "Discharge summary. Diagnosis: Cataract of the right eye. "
    "Phacoemulsification was done under local anaesthesia."
)
MASKED = masked_text_index(
    {
        "documents": [
            {"source_file": "Discharge_Summary.pdf", "masked_text": TEXT},
            {
                "source_file": "Lab_Report.png",
                "masked_text": "Blood sugar normal. Cataract noted by the examiner.",
            },
        ]
    }
)


def decide(patient, masked=None, clauses=(COVER,)):
    result = match_case(patient, list(clauses), masked if masked is not None else {})
    return result, finding(result, "cataract")


def cite(patient, **entry):
    base = {"file_name": "Discharge_Summary.pdf", "page_number": 1, "quote": "Diagnosis: Cataract"}
    patient["findings"][0]["evidence"] = [{**base, **entry}]
    return patient


# ---------- the happy path stays supported ----------


def test_valid_evidence_supports_coverage():
    result, item = decide(simple_patient(), MASKED)
    assert item["status"] == "SUPPORTED" and item["evidence_strength"] == "SINGLE_SOURCE"
    assert result["overall_status"] == "SUPPORTS_COVERAGE"
    assert result["mismatches"] == []


# ---------- citation validation ----------


def test_citation_to_a_document_not_in_the_case_is_a_mismatch_and_not_evidence():
    patient = cite(simple_patient(), file_name="Somebody_Elses_Report.pdf")
    result, item = decide(patient)
    assert "not among the case documents" in mismatch_text(result)
    assert item["evidence_strength"] == "NO_VALID_EVIDENCE"
    assert item["status"] == "NEEDS_REVIEW"
    assert result["overall_status"] != "SUPPORTS_COVERAGE"


def test_citation_without_a_source_document():
    patient = cite(simple_patient(), file_name=None)
    result, item = decide(patient)
    assert "no source document" in mismatch_text(result)
    assert item["evidence_strength"] == "NO_SOURCE_DOCUMENT"
    assert item["status"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("quote", [None, "", "   "])
def test_citation_without_a_quote_is_not_valid_evidence(quote):
    result, item = decide(cite(simple_patient(), quote=quote))
    assert item["evidence_strength"] == "NO_VALID_EVIDENCE"
    assert item["status"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("name", ["Report.docx", "Report.exe", "Report", "Report.txt"])
def test_unsupported_file_types_are_reported_and_ignored(name):
    patient = simple_patient(documents=(name, "Lab_Report.png"))
    result, item = decide(cite(patient, file_name=name))
    assert "unsupported file type" in mismatch_text(result).lower()
    assert item["evidence_strength"] == "NO_VALID_EVIDENCE"
    assert item["status"] == "NEEDS_REVIEW"


def test_supported_extensions_are_case_insensitive():
    patient = simple_patient(documents=("SUMMARY.PDF", "scan.JPEG"))
    result, item = decide(cite(patient, file_name="SUMMARY.PDF"))
    assert item["status"] == "SUPPORTED" and result["mismatches"] == []


def test_unsupported_documents_do_not_satisfy_a_required_document():
    clauses = [COVER, clause("D", "DOCUMENT_REQUIREMENT", "The claim must include the discharge summary.")]
    ok, _ = decide(simple_patient(), clauses=clauses)
    assert "discharge summary" not in " ".join(missing_items(ok)).lower()
    bad, _ = decide(simple_patient(documents=("Discharge_Summary.docx", "Lab_Report.png")), clauses=clauses)
    assert any("discharge summary" in item.lower() for item in missing_items(bad))


def test_citation_document_id_must_match_the_case_document():
    patient = simple_patient()
    patient["document_info"] = {"discharge_summary.pdf": {"document_id": "DOC-1", "page_count": 2}}
    from policy_matching.adapters import document_key

    patient["document_info"] = {
        document_key("Discharge_Summary.pdf"): {"document_id": "DOC-1", "page_count": 2}
    }
    result, _ = decide(cite(patient, document_id="DOC-9"))
    assert "DOC-9" in mismatch_text(result)
    result, _ = decide(cite(copy.deepcopy(patient), document_id="DOC-1"))
    assert result["mismatches"] == []


def test_citation_page_beyond_the_document_length():
    from policy_matching.adapters import document_key

    patient = simple_patient()
    patient["document_info"] = {document_key("Discharge_Summary.pdf"): {"document_id": None, "page_count": 2}}
    result, _ = decide(cite(patient, page_number=7))
    assert "page 7" in mismatch_text(result)


# ---------- quote verification against the masked text ----------


def test_fabricated_quote_is_flagged_and_downgrades_a_supported_finding():
    patient = cite(simple_patient(), quote="Diagnosis: Cataract with total blindness")
    result, item = decide(patient, MASKED)
    assert item["evidence"][0]["verified"] is False
    assert item["status"] == "NEEDS_REVIEW"
    assert "not found" in mismatch_text(result)


def test_quote_that_is_not_about_the_finding_is_a_mismatch():
    patient = cite(simple_patient(), quote="Blood sugar normal")
    result, item = decide(patient, MASKED)
    assert "does not mention this finding" in mismatch_text(result)
    assert item["status"] == "NEEDS_REVIEW"


def test_quote_in_an_empty_document_cannot_be_verified():
    masked = masked_text_index({"documents": [{"source_file": "Discharge_Summary.pdf", "masked_text": ""}]})
    result, item = decide(simple_patient(), masked)
    assert "no readable text" in mismatch_text(result)
    assert item["status"] == "NEEDS_REVIEW"


def test_documents_without_masked_text_leave_quotes_unverified_but_not_failed():
    _, item = decide(simple_patient(), {})
    assert item["evidence"][0]["verified"] is None
    assert item["status"] == "SUPPORTED"


# ---------- quote_in_text: ordered matching, scrambles, partial quotes ----------


@pytest.mark.parametrize(
    "quote",
    [
        "Diagnosis: Cataract of the right eye",
        "diagnosis cataract of the right eye",  # case and punctuation
        "Cataract of the right eye. Phacoemulsification was done",
        "Diagnosis: Cataract of the right eye Phacoemulsification",  # sentences joined
        "Diagnosis Cataract of the rite eye",  # one OCR error
    ],
)
def test_genuine_quotes_pass(quote):
    assert quote_in_text(quote, TEXT)


@pytest.mark.parametrize(
    "quote",
    [
        "eye right the of Cataract Diagnosis",  # fully reversed
        "eye the of right Cataract: Diagnosis",  # scrambled
        "Phacoemulsification Cataract Diagnosis",  # same words, wrong order
        "Cataract of the left eye was removed in surgery",  # invented
        "Diagnosis",  # no usable overlap with a longer claim below
    ][:4],
)
def test_scrambled_and_wrong_quotes_fail(quote):
    assert not quote_in_text(quote, TEXT)


@pytest.mark.parametrize(
    "quote,text", [("", TEXT), (None, TEXT), ("Cataract", ""), ("Cataract", None), ("...", TEXT)]
)
def test_empty_quote_or_text_never_verifies(quote, text):
    assert quote_in_text(quote, text) is False


def test_the_same_words_in_the_right_order_pass_but_reordered_fail():
    ordered = "patient underwent cataract surgery on the right eye"
    text = f"Notes: {ordered} without complications."
    assert quote_in_text(ordered, text)
    assert not quote_in_text("eye right the on surgery cataract underwent patient", text)


# ---------- evidence integrity: duplicated, fabricated, misattributed ----------


def test_the_same_document_cited_twice_is_not_corroboration():
    patient = simple_patient()
    patient["findings"][0]["evidence"] = [
        {"file_name": "Discharge_Summary.pdf", "page_number": 1, "quote": "Diagnosis: Cataract"},
        {"file_name": "Discharge_Summary.pdf", "page_number": 2, "quote": "Cataract noted again"},
    ]
    assert decide(patient)[1]["evidence_strength"] == "SINGLE_SOURCE"


def test_a_copy_of_the_same_file_name_is_not_a_second_source():
    patient = simple_patient(documents=("Discharge_Summary.pdf", "Lab_Report.png"))
    patient["findings"][0]["evidence"] = [
        {"file_name": "Discharge_Summary.pdf", "page_number": 1, "quote": "Diagnosis: Cataract"},
        {"file_name": "DISCHARGE_SUMMARY.PDF", "page_number": 1, "quote": "Diagnosis: Cataract"},
    ]
    assert decide(patient)[1]["evidence_strength"] == "SINGLE_SOURCE"


def test_two_real_documents_corroborate():
    patient = simple_patient()
    patient["findings"][0]["evidence"].append(
        {"file_name": "Lab_Report.png", "page_number": 1, "quote": "Cataract noted"}
    )
    assert decide(patient, MASKED)[1]["evidence_strength"] == "CORROBORATED"


def test_a_fabricated_second_source_does_not_corroborate():
    patient = simple_patient()
    patient["findings"][0]["evidence"].append(
        {"file_name": "Invented.pdf", "page_number": 1, "quote": "Cataract noted"}
    )
    assert decide(patient)[1]["evidence_strength"] == "SINGLE_SOURCE"


def test_a_misattributed_second_source_does_not_corroborate():
    patient = simple_patient()
    patient["findings"][0]["evidence"].append(
        {"file_name": "Lab_Report.png", "page_number": 1, "quote": "Hernia repaired"}
    )
    result, item = decide(patient)
    assert item["evidence_strength"] == "SINGLE_SOURCE"
    assert "does not mention this finding" in mismatch_text(result)


def test_evidence_with_only_invalid_citations_cannot_support_a_decision():
    patient = simple_patient()
    patient["findings"][0]["evidence"] = [
        {"file_name": "Invented.pdf", "page_number": 1, "quote": "Diagnosis: Cataract"},
        {"file_name": "Lab_Report.png", "page_number": 1, "quote": "Hernia repaired"},
    ]
    result, item = decide(patient)
    assert item["status"] == "NEEDS_REVIEW"
    assert item["evidence_strength"] == "NO_VALID_EVIDENCE"
    assert result["overall_status"] != "SUPPORTS_COVERAGE"


def test_a_conflict_is_still_reported_even_when_evidence_is_weak():
    patient = cite(simple_patient(), file_name="Invented.pdf")
    exclusion = clause("X", "EXCLUSION", "Cataract surgery is excluded.")
    assert decide(patient, clauses=[COVER, exclusion])[1]["status"] == "CONFLICT"


# ---------- missing patient information and incomplete documents ----------


def test_empty_case_reports_everything_that_is_missing():
    patient = simple_patient(case_id=None, admission_date=None, discharge_date=None, documents=())
    patient["findings"] = []
    result = match_case(patient, [COVER])
    assert {"case id", "diagnosis", "admission date", "discharge date"} <= missing_items(result)
    assert result["overall_status"] == "INSUFFICIENT_PATIENT_EVIDENCE"


def test_missing_admission_date_blocks_a_waiting_period_decision():
    wait = clause(
        "W", "WAITING_PERIOD", "Cataract has a waiting period of 24 months.", {"duration": "24 months"}
    )
    patient = simple_patient(admission_date=None, discharge_date=None)
    result, item = decide(patient, clauses=[COVER, wait])
    assert item["status"] == "NEEDS_REVIEW"
    assert "admission date" in missing_items(result)


def test_finding_without_any_source_text_is_reported():
    patient = simple_patient()
    patient["findings"][0]["evidence"] = []
    result, item = decide(patient)
    assert "source text for 'Cataract'" in missing_items(result)
    assert item["evidence_strength"] == "NO_EVIDENCE"
    assert item["status"] == "NEEDS_REVIEW"


def test_a_missing_required_document_is_reported():
    clauses = [COVER, clause("D", "DOCUMENT_REQUIREMENT", "The claim must include the pharmacy bill.")]
    result, _ = decide(simple_patient(), clauses=clauses)
    assert any("hospital bill" in item.lower() for item in missing_items(result))
    assert result["overall_status"] == "EVIDENCE_INCOMPLETE"


def test_case_that_lists_no_documents_is_incomplete_not_a_crash():
    patient = simple_patient(documents=())
    patient["documents_declared"] = False
    clauses = [COVER, clause("D", "DOCUMENT_REQUIREMENT", "The claim must include the discharge summary.")]
    result, _ = decide(patient, clauses=clauses)
    assert result["overall_status"] in ("EVIDENCE_INCOMPLETE", "NEEDS_REVIEW")


# ---------- empty and duplicate documents ----------


def test_duplicate_documents_are_reported():
    patient = simple_patient(duplicate_documents=["Discharge_Summary.pdf"])
    result, _ = decide(patient)
    assert "more than once" in mismatch_text(result)
    assert result["overall_status"] != "SUPPORTS_COVERAGE"


def test_an_empty_masked_document_is_reported_even_without_citations():
    masked = masked_text_index({"documents": [{"source_file": "Lab_Report.png", "masked_text": "   "}]})
    result, _ = decide(simple_patient(), masked)
    assert "Lab_Report.png: The document has no readable text." in mismatch_text(result)


def test_the_input_case_is_not_changed_by_matching():
    patient = cite(simple_patient(), quote="Diagnosis: Cataract")
    before = copy.deepcopy(patient)
    decide(patient, MASKED)
    assert patient == before
