"""Bad input: malformed JSON, missing files, wrong structures, unusable ids."""

import json
import subprocess
import sys

import pytest
from helpers import DATA, ROOT, PACKAGES

from policy_matching import InvalidInputError, masked_text_index, normalize_case, package_for_case

CASE = DATA / "sprint1_cases" / "SP-02-001.json"
CLAUSES = DATA / "policy_clauses.json"


def cli(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "run_match.py"), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


# ---------- package_for_case ----------

ROWS = [
    {"case_id": "A-1", "package": "X"},
    {"case_number": "B-2", "package": "Y"},
    {"package": "no id at all"},
    {"case_id": None, "package": "null id"},
    {"case_id": "  ", "package": "blank id"},
]


@pytest.mark.parametrize("case_id", [None, "", "   ", 5, 1.5, [], {}, True])
def test_a_missing_or_odd_case_id_never_matches_a_row(case_id):
    assert package_for_case(ROWS, case_id) is None


def test_case_ids_compare_without_case_or_spaces_and_by_either_key():
    assert package_for_case(ROWS, " a-1 ")["package"] == "X"
    assert package_for_case(ROWS, "B-2")["package"] == "Y"
    assert package_for_case(ROWS, "C-3") is None


def test_two_rows_for_one_case_is_an_error_not_a_guess():
    with pytest.raises(InvalidInputError):
        package_for_case([{"case_id": "A"}, {"case_id": "a "}], "A")


@pytest.mark.parametrize("bad", [{"case_id": "A"}, "text", 5, [1, 2], [["A"]]])
def test_package_output_must_be_a_list_of_objects(bad):
    with pytest.raises(InvalidInputError):
        package_for_case(bad, "A")


def test_no_package_output_is_fine():
    assert package_for_case(None, "A") is None and package_for_case([], "A") is None


# ---------- masked_text_index ----------


@pytest.mark.parametrize(
    "bad",
    [
        [],
        "text",
        {"documents": "x"},
        {"documents": ["x"]},
        {"documents": [{}]},
        {"documents": [{"source_file": None, "masked_text": "t"}]},
        {"documents": [{"source_file": "", "masked_text": "t"}]},
        {"documents": [{"source_file": "  ", "masked_text": "t"}]},
        {"documents": [{"source_file": 5, "masked_text": "t"}]},
        {"documents": [{"source_file": "a.pdf"}]},
        {"documents": [{"source_file": "a.pdf", "masked_text": None}]},
        {"documents": [{"source_file": "a.pdf", "masked_text": 5}]},
        {"documents": [{"source_file": "a.pdf", "masked_text": ["t"]}]},
        {
            "documents": [
                {"source_file": "a.pdf", "masked_text": "one"},
                {"source_file": "A.PDF", "masked_text": "two"},
            ]
        },
    ],
)
def test_bad_masked_output_is_rejected_with_a_clear_error(bad):
    with pytest.raises(InvalidInputError):
        masked_text_index(bad)


def test_good_masked_output_is_accepted():
    index = masked_text_index(
        {
            "documents": [
                {"source_file": "a.pdf", "masked_text": "text"},
                {"source_file": "A.pdf", "masked_text": "text"},  # same file, same text
                {"source_file": "b.png", "masked_text": ""},  # empty text is allowed, it is reported later
            ]
        }
    )
    assert len(index) == 2 and index["b.png"] == ""
    assert masked_text_index(None) == {} and masked_text_index({}) == {}


# ---------- normalize_case ----------


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        "x",
        5,
        {"diagnoses": "flu"},
        {"diagnoses": [5]},
        {"diagnoses": [{"name": 5}]},
        {"documents": "x"},
        {"documents": [{"file_name": ""}]},
        {"documents": [{"file_name": "a.pdf", "page_count": "many"}]},
        {"documents": [{"file_name": "a.pdf", "page_count": 0}]},
    ],
)
def test_malformed_case_structures_raise_a_clear_error(bad):
    with pytest.raises(InvalidInputError):
        normalize_case(bad)


def test_an_empty_case_is_valid_but_empty():
    patient = normalize_case({})
    assert patient["findings"] == [] and patient["documents"] == []


# ---------- the command line ----------


def test_success_exits_with_zero_and_prints_a_report():
    done = cli(CASE, "--clauses", CLAUSES)
    assert done.returncode == 0 and "SP-02-001" in done.stdout


def test_json_output_is_valid_json():
    done = cli(CASE, "--clauses", CLAUSES, "--json")
    assert done.returncode == 0
    assert json.loads(done.stdout)[0]["case_id"] == "SP-02-001"


def test_missing_case_file(tmp_path):
    done = cli(tmp_path / "nope.json", "--clauses", CLAUSES)
    assert done.returncode != 0 and "Could not read" in done.stderr and "Traceback" not in done.stderr


def test_missing_clauses_file(tmp_path):
    done = cli(CASE, "--clauses", tmp_path / "nope.json")
    assert done.returncode != 0 and "Could not read" in done.stderr and "Traceback" not in done.stderr


def test_malformed_json_in_each_input(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    for args in (
        (broken, "--clauses", CLAUSES),
        (CASE, "--clauses", broken),
        (CASE, "--clauses", CLAUSES, "--context", broken),
        (CASE, "--clauses", CLAUSES, "--masked", broken),
        (CASE, "--clauses", CLAUSES, "--package", broken),
    ):
        done = cli(*args)
        assert done.returncode != 0 and "Could not read" in done.stderr, args
        assert "Traceback" not in done.stderr, args


def test_empty_file_and_empty_folder(tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text("", encoding="utf-8")
    assert "Could not read" in cli(empty, "--clauses", CLAUSES).stderr
    folder = tmp_path / "cases"
    folder.mkdir()
    done = cli(folder, "--clauses", CLAUSES)
    assert done.returncode != 0 and "No case JSON files" in done.stderr


@pytest.mark.parametrize(
    "content",
    ["[]", "5", '"text"', "null", '{"diagnoses": "flu"}', '{"documents": [{"file_name": ""}]}'],
)
def test_invalid_case_structures_give_a_clean_error(tmp_path, content):
    bad = tmp_path / "case.json"
    bad.write_text(content, encoding="utf-8")
    done = cli(bad, "--clauses", CLAUSES)
    assert done.returncode != 0 and "Invalid input" in done.stderr and "Traceback" not in done.stderr


@pytest.mark.parametrize("flag", ["--clauses", "--context", "--masked", "--package"])
@pytest.mark.parametrize("content", ['"text"', "5", '{"a": 1}', "[1, 2]", "null"])
def test_invalid_structures_in_side_files_never_crash(tmp_path, flag, content):
    bad = tmp_path / "bad.json"
    bad.write_text(content, encoding="utf-8")
    args = [CASE, "--clauses", CLAUSES]
    if flag == "--clauses":
        args = [CASE, "--clauses", bad]
    else:
        args += [flag, bad]
    done = cli(*args)
    assert "Traceback" not in done.stderr, (flag, content, done.stderr)


def test_no_clause_source_is_an_argument_error():
    done = cli(CASE)
    assert done.returncode == 2 and "--clauses" in done.stderr


def test_unreachable_api_is_a_clean_error():
    done = cli(CASE, "--api", "http://127.0.0.1:9", "--insurer", "X", "--product", "Y")
    assert done.returncode != 0 and "Could not read clauses" in done.stderr and "Traceback" not in done.stderr


def test_package_file_is_used_when_given():
    done = cli(CASE, "--clauses", CLAUSES, "--package", PACKAGES, "--json")
    assert json.loads(done.stdout)[0]["package"] is not None
