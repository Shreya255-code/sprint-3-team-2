"""End to end: Sprint 1 case + Sprint 2 outputs + policy clauses -> verified decision support."""

import copy
import json
import subprocess
import sys
from io import BytesIO
from unittest import mock

import pytest
from helpers import CLAUSES, CONTEXT, DATA, MASKED, PACKAGE_ROWS, ROOT, case, finding, load, run

from policy_matching import format_report, match_case, normalize_case, package_for_case

EXPECTED = {
    "P01-DEMO-001": "NEEDS_REVIEW",
    "SP-02-001": "CONFLICT_FOUND",
    "SP-02-002": "EVIDENCE_INCOMPLETE",
    "SP-02-003": "EVIDENCE_INCOMPLETE",
    "SP-02-004": "EVIDENCE_INCOMPLETE",
    "SP-02-005": "EVIDENCE_INCOMPLETE",
}


@pytest.mark.parametrize("case_id,expected", EXPECTED.items())
def test_every_sample_case_gets_the_expected_overall_status(case_id, expected):
    result = run(case_id)
    assert result["overall_status"] == expected
    assert result["mismatches"] == [], "the synthetic data is consistent, so nothing should be flagged"
    for item in result["findings"]:
        if item["type"] != "procedure" or item["status"] != "INVESTIGATION_SKIPPED":
            assert item["evidence_strength"] in ("CORROBORATED", "SINGLE_SOURCE", "NO_EVIDENCE")


def test_sp_02_001_full_picture():
    result = run("SP-02-001")
    assert result["package"] is not None
    assert "Patient photograph" in {m["item"] for m in result["missing_evidence"]}
    assert any(f["status"] == "CONFLICT" for f in result["findings"])
    assert all(e["verified"] is not False for f in result["findings"] for e in f["evidence"])


@pytest.mark.parametrize("case_id", EXPECTED)
def test_text_report_and_json_round_trip(case_id):
    result = run(case_id)
    assert json.loads(json.dumps(result)) == result
    report = format_report(result)
    assert case_id in report and result["overall_status"] in report


@pytest.mark.parametrize("case_id", EXPECTED)
def test_matching_is_repeatable_and_does_not_change_its_inputs(case_id):
    patient, clauses = case(case_id), copy.deepcopy(CLAUSES)
    before = (copy.deepcopy(patient), copy.deepcopy(clauses), copy.deepcopy(MASKED))
    first = match_case(patient, clauses, MASKED)
    second = match_case(patient, clauses, MASKED)
    assert first == second
    assert (patient, clauses, MASKED) == before


def test_both_input_formats_work():
    summary = load(DATA / "sprint1_cases" / "SP-02-001.json")
    facts = load(DATA / "sprint1_cases" / "P01-DEMO-001.json")
    assert normalize_case(summary)["findings"] and normalize_case(facts)["findings"]


def test_removing_the_clause_set_changes_the_outcome():
    assert match_case(case("SP-02-001"), [], MASKED)["overall_status"] == "NO_APPROVED_POLICY_CLAUSES"


def test_a_tampered_quote_is_caught_by_the_pipeline():
    patient = case("SP-02-001")
    patient["findings"][0]["evidence"][0]["quote"] = "completely invented clinical statement about nothing"
    result = match_case(patient, CLAUSES, MASKED)
    assert result["mismatches"]
    assert result["findings"][0]["evidence"][0]["verified"] is False


def cli(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "run_match.py"), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def test_command_line_matches_the_library_for_the_whole_folder():
    done = cli(
        DATA / "sprint1_cases",
        "--clauses", DATA / "policy_clauses.json",
        "--context", DATA / "case_context.json",
        "--masked", DATA / "masked_text.json",
        "--package", DATA / "sprint2_package_matching_output.json",
        "--json",
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    by_id = {r["case_id"]: r for r in json.loads(done.stdout)}
    assert set(by_id) == set(EXPECTED)
    for case_id, result in by_id.items():
        assert result == run(case_id), case_id


def test_live_api_mode_reads_every_page_with_a_mocked_server():
    import run_match

    pages = [
        {"results": CLAUSES[:3], "pages": 2},
        {"results": CLAUSES[3:], "pages": 2},
    ]

    class Reply(BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    replies = [Reply(json.dumps(page).encode()) for page in pages]
    with mock.patch.object(run_match.urllib.request, "urlopen", side_effect=replies) as opened:
        clauses = run_match.load_clauses_from_api("http://x", "Insurer", "Product")
    assert clauses == CLAUSES and opened.call_count == 2


def test_package_lookup_is_consistent_with_the_runner():
    assert package_for_case(PACKAGE_ROWS, "SP-02-001") is not None
    assert finding(run("SP-02-001"), "") is not None
    assert set(CONTEXT) >= {"SP-02-001"}
