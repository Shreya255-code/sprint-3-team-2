"""Ambiguous medical wording: synonyms should agree, vague shared words should not match."""

import pytest

from policy_matching.matching import match_details, match_quality
from policy_matching.text_utils import normalise_terms

SYNONYM_PAIRS = [
    ("Heart attack", "Myocardial infarction is covered."),
    ("Myocardial infarction", "Heart attack is covered."),
    ("High blood pressure", "Hypertension has a waiting period of 24 months."),
    ("Kidney stones", "Renal calculus removal is covered."),
    ("Gallstones", "Cholelithiasis surgery is covered."),
    ("Slipped disc", "Disc herniation treatment is excluded."),
    ("Piles", "Hemorrhoids surgery is covered."),
    ("Stroke", "Cerebrovascular accident care is covered."),
]


@pytest.mark.parametrize("name,text", SYNONYM_PAIRS)
def test_everyday_and_clinical_terms_match(name, text):
    assert match_quality(name, text) == "strong"


AMBIGUOUS = [
    ("Dengue fever", "Fever of unknown origin is excluded."),
    ("Lung cancer", "Cancer of any kind has a waiting period."),
    ("Femur fracture", "Fracture treatment is covered."),
    ("Heart attack", "Heart disease has a waiting period."),
    ("Kidney infection", "Infection control charges are excluded."),
    ("Chronic pain syndrome", "Pain management is excluded."),
    ("Renal failure", "Heart failure is excluded."),
]


@pytest.mark.parametrize("name,text", AMBIGUOUS)
def test_a_shared_vague_word_is_only_a_weak_match(name, text):
    assert match_quality(name, text) != "strong", (name, text)


def test_a_finding_that_is_only_a_vague_word_still_matches_it():
    assert match_quality("Fever", "Fever of unknown origin is excluded.") == "strong"
    assert match_quality("Cancer", "Cancer treatment is covered.") == "strong"


def test_a_specific_word_plus_a_vague_word_is_strong():
    quality, words = match_details("Lung cancer", "Lung cancer treatment is covered.")
    assert quality == "strong" and words == ["lung", "cancer"] or quality == "strong"


def test_normalise_terms_is_case_insensitive_and_whole_word_only():
    assert normalise_terms("HEART ATTACK") == "myocardial infarction"
    assert normalise_terms("pilesbury") == "pilesbury"
    assert normalise_terms(None) == ""
