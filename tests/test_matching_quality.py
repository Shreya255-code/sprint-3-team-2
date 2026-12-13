"""Weak matching: unrelated clauses must not look like a match."""

import pytest
from helpers import CLAUSES, case

from policy_matching.matching import best_match, best_match_quality, match_details, match_quality

UNRELATED = [
    ("Hernia", "Herniation of a disc is excluded."),
    ("Pneumonia", "Pneumonitis caused by radiation is covered."),
    ("Appendicitis", "Appendix removal for cosmetic reasons is excluded."),
    ("Diabetes", "Diabetic retinopathy treatment is covered."),
    ("Cataract", "Hernia repair is covered."),
    ("Fracture of femur", "Dental treatment is covered."),
    ("Acute appendicitis", "Acute illness in-patient treatment is covered."),
    ("Chronic kidney disease", "Chronic conditions need a long waiting period."),
    ("Severe sepsis", "Severe accidental injury is covered."),
    ("Treatment", "Medical treatment expenses are covered."),  # only generic words
    ("Surgery", "Surgery in a hospital is covered."),
]


@pytest.mark.parametrize("name,text", UNRELATED)
def test_unrelated_clauses_do_not_get_a_strong_match(name, text):
    assert match_quality(name, text) != "strong", (name, text)


@pytest.mark.parametrize("name,text", UNRELATED[:7])
def test_clearly_unrelated_clauses_get_no_match_at_all(name, text):
    assert match_quality(name, text) is None


@pytest.mark.parametrize(
    "name,text",
    [
        ("Cataract", "Cataract surgery is covered."),
        ("cataract", "CATARACT SURGERY IS COVERED."),
        ("Acute appendicitis", "Appendicitis is covered."),
        ("Fractured femur", "Fracture of the femur is covered."),
        ("Inguinal hernia", "Hernia repair is covered."),
        ("Type 2 diabetes mellitus", "Diabetes mellitus has a waiting period of 24 months."),
        ("Pneumonia", "Pneumonia and bronchitis treatment is covered."),
    ],
)
def test_real_matches_are_found(name, text):
    assert match_quality(name, text) in ("strong", "weak")


def test_words_in_different_sentences_are_not_joined():
    quality, words = match_details(
        "Renal failure", "Dialysis is covered. Renal care is excluded. Failure is rare."
    )
    assert words == ["renal"]  # only the sentence that matched best is used


def test_a_named_variant_makes_the_match_weak():
    assert match_quality("Lung cancer", "Breast cancer is excluded.") != "strong"
    assert match_quality("Cataract", "Cataract surgery is covered.") == "strong"


def test_known_limit_one_shared_key_word_can_still_match():
    """Keyword matching cannot tell these apart; matched_on makes the reviewer see why."""
    quality, words = match_details("Dengue fever", "Fever of unknown origin is excluded.")
    assert quality == "strong" and words == ["fever"]


@pytest.mark.parametrize(
    "name,text", [(None, "Cataract is covered."), ("Cataract", None), ("", ""), (None, None)]
)
def test_missing_inputs_never_match(name, text):
    assert match_quality(name, text) is None


def test_best_match_uses_the_strongest_alias():
    names = ["Hiatus", "Hernia"]
    assert best_match_quality(names, "Hernia repair is covered.") == "strong"
    assert best_match(names, "Dental care is covered.") == (None, [])


def test_every_sample_finding_matches_only_clauses_about_it():
    """Golden sweep: each (finding, clause) pair that matches shares a medical word."""
    for case_id in ("SP-02-001", "SP-02-002", "SP-02-003", "SP-02-004", "SP-02-005", "P01-DEMO-001"):
        for item in case(case_id)["findings"]:
            for clause in CLAUSES:
                text = clause.get("exact_text") or ""
                quality, words = match_details(item["name"], text)
                if quality:
                    assert words, (case_id, item["name"], clause["clause_id"])
                    assert all(word in text.lower() or word[:-1] in text.lower() for word in words)
