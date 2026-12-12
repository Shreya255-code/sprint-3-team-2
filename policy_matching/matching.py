"""Decide how well a policy clause is about a patient finding.

    strong  the clause names the finding's key words
    weak    the clause shares a word but is probably about something else:
              - it shares fewer than a third of the finding's key words, or
              - it names a different variant, e.g. "hiatus hernia" for an
                "inguinal hernia" (an extra medical word sits in front of the match)
    None    the clause is not about the finding

Weak matches are never used as proof; the rules send them to a person.
"""

import re

from .text_utils import DESCRIPTOR_WORDS, GENERIC_WORDS, STOP_WORDS, keywords, stem

MIN_KEY_WORD_LENGTH = 5
SKIPPABLE = STOP_WORDS | GENERIC_WORDS | DESCRIPTOR_WORDS


def _names_a_different_variant(sentence_words, index, finding_stems):
    """True when the word before a match is an extra medical word the finding lacks."""
    if index == 0:
        return False
    before = sentence_words[index - 1]
    return not (len(before) < 4 or before in SKIPPABLE or stem(before) in finding_stems)


def match_quality(finding_name, clause_text):
    wanted = keywords(finding_name, drop_descriptors=True)
    if not wanted:
        return None
    finding_stems = keywords(finding_name)

    shared, clean_mention = set(), False
    for sentence in re.split(r"[.;:\n]+", (clause_text or "").lower()):
        words = re.findall(r"[a-z]+", sentence)
        for index, word in enumerate(words):
            key = stem(word)
            if key in wanted and len(key) >= MIN_KEY_WORD_LENGTH:
                shared.add(key)
                if not _names_a_different_variant(words, index, finding_stems):
                    clean_mention = True

    if not shared:
        return None
    if len(shared) * 3 < len(wanted) or not clean_mention:
        return "weak"
    return "strong"


def best_match_quality(names, clause_text):
    """Best quality over several names (a procedure also uses its diagnoses)."""
    qualities = {match_quality(name, clause_text) for name in names}
    if "strong" in qualities:
        return "strong"
    return "weak" if "weak" in qualities else None
