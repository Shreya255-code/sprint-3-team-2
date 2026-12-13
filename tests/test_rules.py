"""Negation, exceptions, conditional coverage, overlapping clauses and final decisions."""

import pytest
from helpers import CLAUSES, case, clause, finding, run, simple_patient

from policy_matching import match_case

GENERAL = clause("G-1", "COVERAGE", "In-patient hospitalisation for illness is payable.")


def cataract(clauses, **overrides):
    return finding(match_case(simple_patient("Cataract", **overrides), clauses), "cataract")


# ---------- negated coverage is never "covered" ----------

NEGATED_COVERAGE = [
    "Cataract surgery is not covered.",
    "Cataract surgery isn't covered.",
    "Cataract surgery isn’t covered.",  # curly apostrophe
    "Cataract surgery IS NOT COVERED.",
    "No cover is available for cataract surgery.",
    "Cataract surgery will never be paid.",
    "Cataract surgery cannot be claimed.",
    "Cataract surgery shall not be payable.",
    "Neither cataract surgery nor lens implants are covered.",
    "Cataract surgery is excluded.",
    "Cataract surgery is covered except for premium lenses.",
    "Cataract surgery is covered unless it is cosmetic.",
    "Cataract surgery is covered without any room upgrade.",
    "Cataract surgery claims are denied.",
    "Patients are ineligible for cataract surgery cover.",
    "Cataract surgery is non-payable.",
    "None of the cataract surgery costs are covered.",
]


@pytest.mark.parametrize("text", NEGATED_COVERAGE)
def test_negated_specific_coverage_is_never_supported(text):
    result = cataract([clause("N", "COVERAGE", text)])
    assert result["status"] == "NEEDS_REVIEW", text
    assert "negation" in " ".join(result["reasons"])


@pytest.mark.parametrize("text", NEGATED_COVERAGE)
def test_negated_coverage_does_not_override_a_plain_general_benefit(text):
    """The general benefit is a separate clause; a negated cataract clause still forces review."""
    result = cataract([GENERAL, clause("N", "COVERAGE", text)])
    assert result["status"] == "NEEDS_REVIEW"


@pytest.mark.parametrize(
    "text",
    [
        "In-patient hospitalisation is not payable.",
        "In-patient hospitalisation isn't covered.",
        "No in-patient hospitalisation expenses are paid.",
        "Hospitalisation expenses are excluded.",
        "In-patient hospitalisation is covered except on weekends.",
    ],
)
def test_negated_general_benefit_is_never_used(text):
    result = cataract([clause("N", "COVERAGE", text)])
    assert result["status"] != "SUPPORTED"
    assert result["status"] == "NO_POLICY_MATCH"


@pytest.mark.parametrize(
    "text",
    [
        "Cataract surgery is covered.",
        "Day care cataract surgery is payable up to the sum insured.",
        "Cataract surgery is covered when performed in a hospital.",
        "Cataract surgery is reimbursed at actual cost.",
    ],
)
def test_plain_coverage_is_still_supported(text):
    assert cataract([clause("P", "COVERAGE", text)])["status"] == "SUPPORTED"


def test_team1_negations_attribute_blocks_support():
    plain_words = clause("N", "COVERAGE", "Cataract surgery is payable.", {"negations": ["not payable"]})
    assert cataract([plain_words])["status"] == "NEEDS_REVIEW"
    empty = clause("N", "COVERAGE", "Cataract surgery is payable.", {"negations": []})
    assert cataract([empty])["status"] == "SUPPORTED"


# ---------- conditional coverage ----------


@pytest.mark.parametrize(
    "text",
    [
        "Cataract surgery is covered provided that pre-authorization is obtained.",
        "Cataract surgery is covered only if the lens is standard.",
        "Cataract surgery is covered only when done in a network hospital.",
        "Cataract surgery is covered only after 12 months.",
        "Cataract surgery is covered on condition that the stay is planned.",
    ],
)
def test_conditional_coverage_needs_review(text):
    result = cataract([GENERAL, clause("C", "COVERAGE", text)])
    assert result["status"] == "NEEDS_REVIEW"
    assert "condition" in " ".join(result["reasons"])


def test_conditional_general_benefit_is_not_used_as_blanket_cover():
    only_if = clause("C", "COVERAGE", "In-patient hospitalisation is payable provided that a bill is filed.")
    assert cataract([only_if])["status"] == "NO_POLICY_MATCH"


# ---------- exclusions: exceptions and double negatives ----------


def test_plain_exclusion_conflicts():
    result = cataract([GENERAL, clause("X", "EXCLUSION", "Cataract surgery is excluded.")])
    assert result["status"] == "CONFLICT"


@pytest.mark.parametrize(
    "text",
    [
        "Cataract surgery is excluded except after an accident.",
        "Cataract surgery is excluded unless it is medically necessary.",
        "Cataract surgery is excluded other than for children.",
        "Cataract surgery is excluded save for accidental injury.",
        "Cataract surgery is excluded provided that it is cosmetic.",
        "Cataract surgery is excluded, subject to the schedule.",
    ],
)
def test_exclusion_with_an_exception_needs_review(text):
    assert cataract([GENERAL, clause("X", "EXCLUSION", text)])["status"] == "NEEDS_REVIEW"


@pytest.mark.parametrize(
    "text",
    [
        "Cataract surgery is not excluded.",
        "Cataract surgery is never excluded.",
        "No exclusion applies to cataract surgery.",
        "Cataract surgery is not subject to exclusion after one year.",
        "Cataract surgery is without exclusions.",
        "Cataract surgery is NOT EXCLUDED.",
    ],
)
def test_double_negative_exclusion_is_not_read_as_a_conflict(text):
    result = cataract([GENERAL, clause("X", "EXCLUSION", text)])
    assert result["status"] == "NEEDS_REVIEW"
    assert "double negative" in " ".join(result["reasons"])


def test_a_separate_exception_clause_downgrades_the_conflict():
    exclusion = clause("X", "EXCLUSION", "Cataract surgery is excluded.")
    exception = clause("E", "EXCEPTION", "Cataract surgery after an accident is allowed.")
    result = cataract([GENERAL, exclusion, exception])
    assert result["status"] == "NEEDS_REVIEW"
    assert "separate exception clause" in " ".join(result["reasons"])


def test_an_exception_about_another_condition_changes_nothing():
    exclusion = clause("X", "EXCLUSION", "Cataract surgery is excluded.")
    exception = clause("E", "EXCEPTION", "Hernia repair after an accident is allowed.")
    assert cataract([GENERAL, exclusion, exception])["status"] == "CONFLICT"


def test_team1_exceptions_attribute_downgrades_the_conflict():
    exclusion = clause("X", "EXCLUSION", "Cataract surgery is excluded.", {"exceptions": ["accident"]})
    assert cataract([GENERAL, exclusion])["status"] == "NEEDS_REVIEW"


# ---------- overlapping and conflicting clauses ----------


def test_coverage_and_exclusion_for_the_same_condition_conflict():
    clauses = [
        clause("C", "COVERAGE", "Cataract surgery is covered."),
        clause("X", "EXCLUSION", "Cataract surgery is excluded."),
    ]
    result = match_case(simple_patient("Cataract"), clauses)
    assert finding(result, "cataract")["status"] == "CONFLICT"
    assert result["overall_status"] == "CONFLICT_FOUND"


def test_coverage_and_exclusion_with_exception_is_a_review():
    clauses = [
        clause("C", "COVERAGE", "Cataract surgery is covered."),
        clause("X", "EXCLUSION", "Cataract surgery is excluded unless done as day care."),
    ]
    assert cataract(clauses)["status"] == "NEEDS_REVIEW"


def test_negated_and_plain_coverage_together_are_a_review():
    clauses = [
        clause("C1", "COVERAGE", "Cataract surgery is covered."),
        clause("C2", "COVERAGE", "Cataract surgery is not covered for the second eye."),
    ]
    assert cataract(clauses)["status"] == "NEEDS_REVIEW"


def test_any_failed_waiting_period_wins_over_a_passed_one():
    clauses = [
        GENERAL,
        clause(
            "W1", "WAITING_PERIOD", "Cataract has a waiting period of 24 months.", {"duration": "24 months"}
        ),
        clause(
            "W2", "WAITING_PERIOD", "Cataract has a waiting period of 36 months.", {"duration": "36 months"}
        ),
    ]
    patient = simple_patient("Cataract")
    patient["case_context"]["policy_start_date"] = "2023-01-01"  # 24 months over, 36 not yet
    result = finding(match_case(patient, clauses), "cataract")
    assert result["status"] == "CONFLICT"
    assert "2026-01-01" in " ".join(result["reasons"])
    patient["case_context"]["policy_start_date"] = "2021-01-01"  # both over
    assert finding(match_case(patient, clauses), "cataract")["status"] == "SUPPORTED"


def test_duplicate_clauses_do_not_change_the_decision():
    once = cataract([clause("C", "COVERAGE", "Cataract surgery is covered.")])
    twice = cataract([clause("C", "COVERAGE", "Cataract surgery is covered.")] * 2)
    assert once["status"] == twice["status"] == "SUPPORTED"
    exclusion = [clause("X", "EXCLUSION", "Cataract surgery is excluded.")] * 3
    assert cataract(exclusion)["status"] == "CONFLICT"


def test_unapproved_clauses_never_decide_anything():
    for status in ("PENDING", "REJECTED", "NEEDS_REVIEW", None, "approved"):
        exclusion = clause("X", "EXCLUSION", "Cataract surgery is excluded.", status=status)
        assert cataract([GENERAL, exclusion])["status"] == "SUPPORTED", status
    pending_coverage = clause("C", "COVERAGE", "Cataract surgery is covered.", status="PENDING")
    patient = simple_patient("Cataract", admission_date=None, discharge_date=None)
    result = match_case(patient, [pending_coverage])
    assert result["overall_status"] == "NO_APPROVED_POLICY_CLAUSES"


def test_weak_exclusion_with_strong_coverage_is_a_review_not_support_or_conflict():
    clauses = [
        clause("C", "COVERAGE", "Hernia repair is covered."),
        clause("X", "EXCLUSION", "Hiatus hernia is excluded."),
    ]
    patient = simple_patient("Inguinal hernia")
    assert finding(match_case(patient, clauses), "hernia")["status"] == "NEEDS_REVIEW"


def test_procedure_is_judged_with_its_diagnosis():
    patient = simple_patient("Cataract")
    patient["findings"].append(
        {
            "fact_id": None,
            "type": "procedure",
            "name": "Phacoemulsification",
            "event_date": "2025-03-02",
            "evidence": [
                {"file_name": "Discharge_Summary.pdf", "page_number": 1, "quote": "Phacoemulsification done"}
            ],
        }
    )
    result = match_case(patient, [GENERAL, clause("X", "EXCLUSION", "Cataract surgery is excluded.")])
    assert {f["status"] for f in result["findings"]} == {"CONFLICT"}


# ---------- the final decision stays consistent with the findings ----------


def test_overall_status_priority():
    supported = clause("C", "COVERAGE", "Cataract surgery is covered.")
    conflict = clause("X", "EXCLUSION", "Hernia repair is excluded.")
    review = clause("R", "EXCLUSION", "Fracture care is excluded unless accidental.")

    def two_findings(second, clauses):
        patient = simple_patient("Cataract")
        extra = simple_patient(second)["findings"][0]
        patient["findings"].append(extra)
        return match_case(patient, clauses)["overall_status"]

    assert two_findings("Hernia", [supported, conflict]) == "CONFLICT_FOUND"
    assert two_findings("Fracture", [supported, review]) == "NEEDS_REVIEW"
    assert two_findings("Fracture", [supported, review, conflict]) == "NEEDS_REVIEW"
    assert two_findings("Hernia", [supported, conflict, review]) == "CONFLICT_FOUND"


def test_one_unmatched_diagnosis_prevents_a_clean_supported_result():
    patient = simple_patient("Cataract", admission_date=None, discharge_date=None)
    patient["findings"].append(simple_patient("Migraine")["findings"][0])
    result = match_case(patient, [clause("C", "COVERAGE", "Cataract surgery is covered.")])
    assert result["overall_status"] == "NEEDS_REVIEW"


def test_a_mismatch_prevents_a_clean_supported_result():
    patient = simple_patient("Cataract")
    patient["admission_date"], patient["discharge_date"] = "2025-03-10", "2025-03-01"
    result = match_case(patient, [clause("C", "COVERAGE", "Cataract surgery is covered.")])
    assert result["overall_status"] == "NEEDS_REVIEW"


def test_sample_clause_set_gives_stable_decisions():
    assert [run(c)["overall_status"] for c in ("SP-02-001", "SP-02-002", "P01-DEMO-001")] == [
        "CONFLICT_FOUND",
        "EVIDENCE_INCOMPLETE",
        "NEEDS_REVIEW",
    ]
    patient = case("SP-02-001")
    assert (
        match_case(patient, list(reversed(CLAUSES)))["overall_status"] == "CONFLICT_FOUND"
    )  # order does not matter
