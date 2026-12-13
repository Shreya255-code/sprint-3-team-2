"""Small text and date helpers shared by the matching rules."""

import calendar
import re
from datetime import date, timedelta

STOP_WORDS = {
    "neither",
    "nor",
    "never",
    "none",
    "nil",
    "without",
    "except",
    "unless",
    "cannot",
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
    "indirect",
    "direct",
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


# Everyday wording and the clinical term policies use for it. Both sides are
# rewritten before matching, so "heart attack" and "myocardial infarction" agree.
SYNONYMS = {
    "heart attack": "myocardial infarction",
    "high blood pressure": "hypertension",
    "kidney stones": "renal calculus",
    "kidney stone": "renal calculus",
    "renal stones": "renal calculus",
    "renal stone": "renal calculus",
    "gall stones": "cholelithiasis",
    "gall stone": "cholelithiasis",
    "gallstones": "cholelithiasis",
    "gallstone": "cholelithiasis",
    "kidney failure": "renal failure",
    "herniated disc": "disc herniation",
    "slipped disc": "disc herniation",
    "piles": "hemorrhoids",
    "haemorrhoids": "hemorrhoids",
    "stroke": "cerebrovascular accident",
    "tumour": "tumor",
}
_SYNONYM_PATTERN = re.compile(
    r"\b(" + "|".join(sorted(map(re.escape, SYNONYMS), key=len, reverse=True)) + r")\b"
)

# Words that name a kind of problem, not a condition: "fever" alone does not say which one.
AMBIGUOUS_WORDS = {
    "fever", "pain", "cancer", "disease", "infection", "injury", "failure", "syndrome",
    "disorder", "tumor", "fracture", "ulcer", "bleeding", "inflammation",
}  # fmt: skip


def normalise_terms(text):
    """Lower-case text with everyday wording replaced by the clinical term."""
    return _SYNONYM_PATTERN.sub(lambda found: SYNONYMS[found.group(1)], (text or "").lower())


def ordered_tokens(text):
    """Lower-case words and numbers in the order they appear."""
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def tokens(text):
    """The set of whole lower-case words and numbers in a text."""
    return set(ordered_tokens(text))


def stem(word):
    """Very light stemming so 'surgeries' and 'surgery', 'fractured' and 'fracture' compare equal."""
    if word.endswith("ies") and len(word) > 5:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    return word[:-1] if word.endswith("e") and len(word) > 5 else word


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


UNITS = ("day", "week", "month", "year")
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_ONES = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
NUMBER_WORDS = {
    **_ONES,
    **_TENS,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    **{f"{tens} {ones}": _TENS[tens] + _ONES[ones] for tens in _TENS for ones in _ONES},
}


def _number_before(words, index):
    """Read the number written just before words[index]: '24', 'thirty six' or 'two'."""
    if index >= 1 and re.fullmatch(r"\d+(\.\d+)?", words[index - 1]):
        return float(words[index - 1])
    for size in (2, 1):
        start = index - size
        if start >= 0 and " ".join(words[start:index]) in NUMBER_WORDS:
            return float(NUMBER_WORDS[" ".join(words[start:index])])
    return None


def parse_duration(text):
    """Find '24 months', 'thirty-six (36) months', '1.5 years', '30 days'.

    Returns (amount, unit) with unit one of day/week/month/year, or None.
    """
    plain = re.sub(r"(?<=\d),(?=\d{3})", "", (text or "").lower())  # 1,000 days -> 1000 days
    words = re.findall(r"\d+\.\d+|\d+|[a-z]+", plain)
    for index, word in enumerate(words):
        unit = word[:-1] if word.endswith("s") else word
        if unit in UNITS:
            amount = _number_before(words, index)
            if amount is not None:
                return amount, unit
    return None


def add_months(start, months):
    """Add whole months to a date, clamping to the end of shorter months."""
    total = start.month - 1 + months
    year = start.year + total // 12
    month = total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def waiting_period_end(start, text):
    """First date after the waiting period described in text, or None if unclear.

    A period too long to be a real date (for example 99999 years) is unclear too.
    """
    parsed = parse_duration(text)
    if parsed is None:
        return None
    amount, unit = parsed
    try:
        if unit == "day":
            return start + timedelta(days=round(amount))
        if unit == "week":
            return start + timedelta(days=round(amount * 7))
        if unit == "month":
            if amount.is_integer():
                return add_months(start, int(amount))
            return start + timedelta(days=round(amount * 30))
        return add_months(start, round(amount * 12))
    except (ValueError, OverflowError):
        return None


def parse_date(value):
    """Accept an ISO date string or a date; None for blank or invalid."""
    if not value:
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip().split("T")[0]  # tolerate spaces and a time part
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None
