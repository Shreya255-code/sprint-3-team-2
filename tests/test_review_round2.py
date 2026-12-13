"""Stricter quotes, citation metadata, document types and API paging."""

import io
import json
from unittest import mock

import pytest
from helpers import clause, finding, simple_patient

import run_match
from policy_matching import masked_text_index, match_case
from policy_matching.adapters import document_key, quote_match
from policy_matching.rules import check_documents

TEXT = (
    "The patient was admitted with a severe cataract of the right eye "
    "and underwent surgery without any complication."
)

# ---------- quote verification: exact, approximate, altered ----------


def test_exact_and_approximate_are_told_apart():
    assert quote_match("severe cataract of the right eye", TEXT) == "exact"
    assert quote_match("severe cataract of the rite eye", TEXT) == "approximate"
    assert quote_match("severe glaucoma of the right eye", TEXT) != "exact"  # a person must look


@pytest.mark.parametrize(
    "altered",
    [
        "underwent surgery with any complication",  # "without" dropped
        "underwent surgery without any complication in the left eye",
        "admitted with a severe cataract of the right eye and underwent two surgeries "
        "without any complication",
        "was admitted with a cataract of the right eye and did not undergo surgery "
        "without any complication",
    ],
)
def test_altered_quotes_are_not_accepted_as_exact(altered):
    assert quote_match(altered, TEXT) != "exact"


def test_dropping_a_negation_or_a_number_is_never_approximate():
    text = "Patient did not have fever for 3 days after the operation was done"
    assert quote_match("Patient did have fever for 3 days after the operation was done", text) is None
    assert quote_match("Patient did not have fever for days after the operation was done", text) is None
    assert quote_match("Patient did not have fever for 3 days after the operation was done", text) == "exact"


def test_short_quotes_must_be_exact():
    assert quote_match("severe cataract", TEXT) == "exact"
    assert quote_match("severe cataracts eye", TEXT) is None
    assert quote_match("cataract", "The patient has cataract.") == "exact"


def test_package_codes_in_a_quote_are_ignored():
    assert (
        quote_match("Cataract surgery of the right eye (SE020A)", "Cataract surgery of the right eye done")
        == "exact"
    )


def test_an_approximate_quote_needs_a_person_and_cannot_support_a_decision_alone():
    patient = simple_patient()
    patient["findings"][0]["evidence"][0]["quote"] = "Diagnosis recorded as Cataract of the rite eye today"
    masked = masked_text_index(
        {
            "documents": [
                {
                    "source_file": "Discharge_Summary.pdf",
                    "masked_text": "Diagnosis recorded as Cataract of the right eye today",
                }
            ]
        }
    )
    result = match_case(patient, [clause("C", "COVERAGE", "Cataract surgery is covered.")], masked)
    item = finding(result, "cataract")
    assert item["evidence"][0]["quote_match"] == "approximate" and item["evidence"][0]["verified"] is True
    assert item["status"] == "NEEDS_REVIEW"
    assert any("approximately" in w["detail"] for w in result["warnings"])


# ---------- citation metadata: page counts and ids ----------


def facts_patient(**citation):
    patient = simple_patient(documents=("MRI.pdf", "Notes.png"))
    patient["document_info"] = {
        document_key("MRI.pdf"): {"document_id": "DOC-1", "page_count": 3},
        document_key("Notes.png"): {"document_id": None, "page_count": None},
    }
    entry = {"file_name": "MRI.pdf", "page_number": 1, "quote": "Diagnosis: Cataract", "document_id": "DOC-1"}
    patient["findings"][0]["evidence"] = [{**entry, **citation}]
    return patient


def details(result, key):
    return [x["detail"] for x in result[key]]


COVER = [clause("C", "COVERAGE", "Cataract surgery is covered.")]


def test_complete_metadata_has_no_issues_and_only_the_unchecked_text_warning():
    result = match_case(facts_patient(), COVER)
    assert result["mismatches"] == []
    assert details(result, "warnings") == [
        "Quote from MRI.pdf could not be checked: no masked text was given."
    ]


def test_a_citation_without_a_document_id_is_a_mismatch_when_ids_are_known():
    patient = facts_patient()
    patient["findings"][0]["evidence"].append(
        {"file_name": "MRI.pdf", "page_number": 2, "quote": "Cataract noted again"}
    )
    result = match_case(patient, COVER)
    assert "Citation has no document id, but MRI.pdf is DOC-1." in details(result, "mismatches")


def test_missing_ids_are_not_demanded_from_formats_that_never_carry_them():
    patient = facts_patient(document_id=None)  # no citation has an id, as in the Sprint 1 summary
    assert match_case(patient, COVER)["mismatches"] == []


def test_a_page_with_an_unknown_page_count_is_flagged_as_unverifiable():
    result = match_case(facts_patient(file_name="Notes.png", document_id="DOC-2", page_number=4), COVER)
    assert result["mismatches"] == []
    assert any("Cannot check page 4 of Notes.png" in d for d in details(result, "warnings"))


def test_a_citation_without_a_page_number_is_flagged():
    result = match_case(facts_patient(page_number=None), COVER)
    assert any("No page number" in d for d in details(result, "warnings"))


def test_a_document_id_that_the_case_cannot_confirm_is_flagged():
    result = match_case(facts_patient(file_name="Notes.png", document_id="DOC-9", page_number=1), COVER)
    assert any("Cannot confirm document id DOC-9" in d for d in details(result, "warnings"))


def test_page_beyond_the_page_count_is_still_a_mismatch():
    result = match_case(facts_patient(page_number=9), COVER)
    assert any("page 9" in d for d in details(result, "mismatches"))


# ---------- required documents: name and text ----------

REQUIRE = [clause("D", "DOCUMENT_REQUIREMENT", "The claim must include the discharge summary.")]


def text_of(name, text):
    return {document_key(name): text}


def test_an_unfamiliar_file_name_is_accepted_when_the_text_shows_the_document_type():
    index = text_of("scan0001.pdf", "DISCHARGE SUMMARY. Date of discharge 2025-03-04.")
    assert check_documents(REQUIRE, ["scan0001.pdf"], index) == []
    assert check_documents(REQUIRE, ["scan0001.pdf"], {})[0]["item"] == "discharge summary"


def test_a_matching_file_name_is_not_enough_when_the_text_says_otherwise():
    index = text_of("discharge_copy.pdf", "Pharmacy invoice. Total amount 4500.")
    missing = check_documents(REQUIRE, ["discharge_copy.pdf"], index)
    assert missing and "does not look like one" in missing[0]["why"]


def test_the_file_name_is_trusted_when_there_is_no_text_to_check():
    assert check_documents(REQUIRE, ["Discharge_Summary.pdf"], {}) == []
    assert check_documents(REQUIRE, ["Discharge_Summary.pdf"], text_of("Discharge_Summary.pdf", "  ")) == []


def test_a_second_correct_document_satisfies_the_requirement():
    index = {**text_of("a.pdf", "Pharmacy invoice."), **text_of("b.pdf", "Discharge summary of the patient")}
    assert check_documents(REQUIRE, ["discharge_a.pdf", "b.pdf"], index) == []


# ---------- API pagination ----------


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def load(*pages):
    replies = [Reply(json.dumps(p).encode() if not isinstance(p, bytes) else p) for p in pages]
    with mock.patch.object(run_match.urllib.request, "urlopen", side_effect=replies):
        return run_match.load_clauses_from_api("http://x", "I", "P")


def fail(*pages):
    with pytest.raises(SystemExit) as error:
        load(*pages)
    return str(error.value)


def clause_dict(number):
    return {"clause_id": f"C-{number}"}


def test_a_valid_two_page_response_is_read_in_full():
    pages = [
        {"results": [clause_dict(1)], "pages": 2, "count": 2},
        {"results": [clause_dict(2)], "pages": 2, "count": 2},
    ]
    assert load(*pages) == [clause_dict(1), clause_dict(2)]


def test_a_single_page_response_without_a_pages_value_is_fine():
    assert load({"results": [clause_dict(1)]}) == [clause_dict(1)]


@pytest.mark.parametrize(
    "bad",
    [[], "text", None, {"pages": 1}, {"results": None}, {"results": "x"}, {"results": [1, 2]}],
)
def test_a_response_without_a_list_of_clauses_is_rejected(bad):
    assert "Policy API page 1" in fail(bad)


@pytest.mark.parametrize("pages", [0, -1, "2", 2.5, None, True, 10**6])
def test_a_bad_page_count_is_rejected(pages):
    assert "'pages'" in fail({"results": [], "pages": pages})


def test_an_empty_middle_page_is_rejected_as_incomplete():
    assert "empty" in fail({"results": [], "pages": 2})


def test_a_clause_repeated_on_two_pages_is_rejected():
    assert "more than one page" in fail(
        {"results": [clause_dict(1)], "pages": 2}, {"results": [clause_dict(1)], "pages": 2}
    )


def test_a_wrong_total_count_is_rejected():
    assert "reported 5 clauses but 1" in fail({"results": [clause_dict(1)], "pages": 1, "count": 5})


def test_a_bad_count_type_is_rejected():
    assert "'count'" in fail({"results": [clause_dict(1)], "pages": 1, "count": "1"})


def test_invalid_json_from_the_server_is_a_clean_error():
    assert "Could not read clauses" in fail(b"<html>oops</html>")


def test_pages_that_change_between_requests_are_rejected():
    pages = [{"results": [clause_dict(1)], "pages": 3}, {"results": [clause_dict(2)], "pages": 1}]
    assert "only 1 pages" in fail(*pages)
