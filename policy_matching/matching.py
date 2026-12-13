"""Decide how well a policy clause is about a patient finding.

    strong  the clause names the finding's key words
    weak    the clause shares a word but is probably about something else:
              - the only shared words are vague ("fever", "cancer", "fracture"), or
              - it shares fewer than a third of the finding's key words, or
              - it names a different variant, e.g. "hiatus hernia" for an
                "inguinal hernia" (an extra medical word sits in front of the match)
    None    the clause is not about the finding

Weak matches are never used as proof; the rules send them to a person.
"""

import re

from .text_utils import (
    AMBIGUOUS_WORDS,
    DESCRIPTOR_WORDS,
    GENERIC_WORDS,
    STOP_WORDS,
    keywords,
    normalise_terms,
    stem,
)

MIN_KEY_WORD_LENGTH = 5
AMBIGUOUS_STEMS = {stem(word) for word in AMBIGUOUS_WORDS}
SKIPPABLE = STOP_WORDS | GENERIC_WORDS | DESCRIPTOR_WORDS


def _names_a_different_variant(sentence_words, index, finding_stems):
    """True when the word before a match is an extra medical word the finding lacks."""
    if index == 0:
        return False
    before = sentence_words[index - 1]
    return not (len(before) < 4 or before in SKIPPABLE or stem(before) in finding_stems)


def match_details(finding_name, clause_text):
    """(quality, words) where words are the clause words that matched, for the reviewer."""
    finding_name, clause_text = normalise_terms(finding_name), normalise_terms(clause_text)
    wanted = keywords(finding_name, drop_descriptors=True)
    if not wanted:
        return None, []
    finding_stems = keywords(finding_name)

    best = None  # (shared key words, matched words, clean mention) of the best single sentence
    for sentence in re.split(r"[.;:\n]+", (clause_text or "").lower()):
        words = re.findall(r"[a-z]+", sentence)
        shared, any_length, matched_words, clean_mention = set(), set(), [], False
        for index, word in enumerate(words):
            key = stem(word)
            if key in wanted:
                any_length.add(key)  # short words ("lung") count for telling findings apart
            if key in wanted and len(key) >= MIN_KEY_WORD_LENGTH:
                shared.add(key)
                if word not in matched_words:
                    matched_words.append(word)
                if not _names_a_different_variant(words, index, finding_stems):
                    clean_mention = True
        # words found in different sentences never add up to one match
        if shared and (best is None or (len(shared), clean_mention) > (len(best[0]), best[2])):
            best = (shared, matched_words, clean_mention, any_length)

    if best is None:
        return None, []
    shared, matched_words, clean_mention, any_length = best
    only_ambiguous = any_length <= AMBIGUOUS_STEMS and not wanted <= AMBIGUOUS_STEMS
    if len(shared) * 3 < len(wanted) or not clean_mention or only_ambiguous:
        return "weak", matched_words
    return "strong", matched_words


def match_quality(finding_name, clause_text):
    return match_details(finding_name, clause_text)[0]


def best_match(names, clause_text):
    """Best (quality, words) over several names (a procedure also uses its diagnoses)."""
    results = [match_details(name, clause_text) for name in names]
    for quality in ("strong", "weak"):
        for found, words in results:
            if found == quality:
                return quality, words
    return None, []


def best_match_quality(names, clause_text):
    return best_match(names, clause_text)[0]
