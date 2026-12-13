"""The decision is written in the same clinical_facts format the case came in."""

import copy
import json
import subprocess
import sys

import pytest
from helpers import CLAUSES, CONTEXT, DATA, MASKED, ROOT, load

from policy_matching import export_clinical_facts, match_case, normalize_case

FACTS = DATA / "sprint1_cases" / "P01-DEMO-001.json"
SUMMARY = DATA / "sprint1_cases" / "SP-02-001.json"


def export(path, masked=MASKED):
    raw = load(path)
    patient = normalize_case(raw)
    patient["case_context"] = copy.deepcopy(CONTEXT.get(patient["case_id"], {}))
    result = match_case(patient, CLAUSES, masked)
    return raw, result, export_clinical_facts(raw, result)


def test_the_original_case_is_kept_exactly():
    raw, _, out = export(FACTS)
    assert out["case_number"] == raw["case_number"] and out["hospital"] == raw["hospital"]
    assert out["documents"] == raw["documents"]
    for original, exported in zip(raw["clinical_facts"], out["clinical_facts"]):
        for key, value in original.items():
            if key != "citations":
                assert exported[key] == value
        for old, new in zip(original["citations"], exported["citations"]):
            assert {key: new[key] for key in old} == old  # every original citation field, untouched


def test_every_fact_has_a_policy_match_and_every_citation_its_checks():
    _, result, out = export(FACTS)
    assert len(out["clinical_facts"]) == len(result["findings"]) == 3
    for fact, finding in zip(out["clinical_facts"], result["findings"]):
        match = fact["policy_match"]
        assert match["status"] == finding["status"] and match["clauses"] == finding["clauses"]
        assert set(match) == {"status", "evidence_strength", "basis", "reasons", "clauses"}
        for citation in fact["citations"]:
            assert {"verified", "quote_match", "issues", "warnings"} <= set(citation)


def test_the_case_level_decision_is_added_once():
    _, result, out = export(FACTS)
    block = out["policy_verification"]
    assert block["overall_status"] == result["overall_status"] == "NEEDS_REVIEW"
    assert set(block) == {
        "overall_status",
        "package",
        "mismatches",
        "missing_evidence",
        "warnings",
        "approved_clauses_used",
        "unapproved_clauses_ignored",
        "note",
    }


def test_the_output_is_json_and_can_be_read_back_as_a_case():
    _, _, out = export(FACTS)
    again = json.loads(json.dumps(out))
    assert again == out
    assert [f["name"] for f in normalize_case(again)["findings"]] == [
        f["name"] for f in normalize_case(load(FACTS))["findings"]
    ]


def test_the_input_case_is_not_changed():
    raw = load(FACTS)
    before = copy.deepcopy(raw)
    patient = normalize_case(raw)
    export_clinical_facts(raw, match_case(patient, CLAUSES))
    assert raw == before


def test_citations_are_verified_against_masked_text_when_given():
    raw = load(FACTS)
    masked = {"mri_report.pdf": "Report. There is a disc herniation at L4-L5 level. Impression follows."}
    patient = normalize_case(raw)
    out = export_clinical_facts(raw, match_case(patient, CLAUSES, masked))
    first = out["clinical_facts"][0]["citations"][0]
    assert first["verified"] is True and first["quote_match"] == "exact" and first["issues"] == []
    invented = out["clinical_facts"][1]["citations"][0]  # same document, a quote that is not in the text
    assert invented["verified"] is False and invented["issues"]


def test_a_duplicate_citation_still_gets_its_checks():
    raw = load(FACTS)
    raw["clinical_facts"][1]["citations"].append(copy.deepcopy(raw["clinical_facts"][1]["citations"][0]))
    patient = normalize_case(raw)
    out = export_clinical_facts(raw, match_case(patient, CLAUSES))
    citations = out["clinical_facts"][1]["citations"]
    assert len(citations) == 4 and all("verified" in c for c in citations)


def test_the_summary_format_is_turned_into_facts():
    raw, result, out = export(SUMMARY)
    assert out["case_number"] == "SP-02-001"
    assert len(out["clinical_facts"]) == len(result["findings"])
    for number, fact in enumerate(out["clinical_facts"], start=1):
        assert fact["fact_id"] == f"F-{number:03d}" and fact["category"] in ("DIAGNOSIS", "PROCEDURE")
        assert "policy_match" in fact and all("verified" in c for c in fact["citations"])
    assert out["documents"] == raw["documents"]
    assert out["policy_verification"]["overall_status"] == result["overall_status"]


def test_a_result_from_another_case_is_refused():
    raw, result, _ = export(FACTS)
    raw["clinical_facts"].pop()
    with pytest.raises(ValueError):
        export_clinical_facts(raw, result)


def cli(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "run_match.py"), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def test_cli_facts_format_for_one_case_is_one_object():
    done = cli(FACTS, "--clauses", DATA / "policy_clauses.json", "--format", "facts")
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert (
        isinstance(out, dict)
        and out["case_number"] == "P01-DEMO-001"
        and out["hospital"] == "City Care Hospital"
    )


def test_cli_facts_format_for_a_folder_is_a_list():
    done = cli(DATA / "sprint1_cases", "--clauses", DATA / "policy_clauses.json", "--format", "facts")
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert isinstance(out, list) and len(out) == 6
    assert all("clinical_facts" in case and "policy_verification" in case for case in out)


def test_cli_default_output_is_unchanged():
    done = cli(FACTS, "--clauses", DATA / "policy_clauses.json", "--json")
    assert "overall_status" in json.loads(done.stdout)[0]
