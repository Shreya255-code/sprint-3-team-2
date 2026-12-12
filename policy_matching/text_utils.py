"""Small text and date helpers shared by the matching rules."""

import calendar
import re
from datetime import date

STOP_WORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "are",
    "will",
    "any",
    "such",
    "shall",
    "not",
    "has",
    "have",
    "been",
    "its",
    "their",
    "which",
    "under",
    "than",
    "other",
    "when",
    "where",
    "only",
    "also",
    "may",
    "can",
    "all",
    "per",
    "company",
    "insured",
    "policy",
    "person",
    "following",
}

# Words that describe a finding but do not identify it ("right eye", "acute ...").
DESCRIPTOR_WORDS = {
    "right",
    "left",
    "bilateral",
    "acute",
    "chronic",
    "severe",
    "mild",
    "moderate",
    "community",
    "acquired",
    "primary",
    "secondary",
    "type",
    "mature",
    "senile",
    "eye",
    "symptomatic",
    "open",
    "without",
}

# Words so common in policy wording that sharing them proves nothing.
GENERIC_WORDS = {
    "treatment",
    "surgery",
    "procedure",
    "hospital",
    "hospitalisation",
    "hospitalization",
    "medical",
    "expense",
    "disease",
    "illness",
    "injury",
    "cover",
    "claim",
    "benefit",
    "care",
    "test",
    "therapy",
    "condition",
    "repair",
    "level",
}


def tokens(text):
    """Whole lower-case words and numbers in a text."""
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def stem(word):
    """Very light stemming so 'surgeries' and 'surgery' compare equal."""
    if word.endswith("ies") and len(word) > 5:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def keywords(text, drop_descriptors=False):
    """Meaningful stemmed words in a text.

    drop_descriptors=True also removes descriptor and generic words, leaving
    only the words that identify a condition or treatment.
    """
    result = set()
    for word in re.findall(r"[a-z]{3,}", (text or "").lower()):
        if word in STOP_WORDS:
            continue
        if drop_descriptors and (word in DESCRIPTOR_WORDS or word in GENERIC_WORDS):
            continue
        result.add(stem(word))
    return result


def shares_key_word(finding_name, other_text):
    """True when the text mentions a key word (5+ letters) of the finding."""
    wanted = keywords(finding_name, drop_descriptors=True)
    return any(len(word) >= 5 for word in wanted & keywords(other_text, True))


def parse_duration_months(text):
    """Turn '24 months' / '3 years' / '30 days' into months. None if unclear."""
    match = re.search(r"(\d+)\s*(day|week|month|year)s?", (text or "").lower())
    if not match:
        return None
    number, unit = int(match.group(1)), match.group(2)
    per_month = {"day": 1 / 30, "week": 1 / 4.345, "month": 1, "year": 12}
    return number * per_month[unit]


def add_months(start, months):
    """Add whole months to a date, clamping to the end of shorter months."""
    total = start.month - 1 + round(months)
    year = start.year + total // 12
    month = total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def parse_date(value):
    """Accept an ISO date string or a date; None for blank or invalid."""
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None
