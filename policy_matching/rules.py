"""Rules that compare ONE patient finding with the approved policy clauses.

Finding statuses:
    SUPPORTED        a coverage clause fits and nothing blocks it
    CONFLICT         an exclusion or waiting period blocks it
    NEEDS_REVIEW     the policy wording is not clear enough to decide
    NO_POLICY_MATCH  no approved clause is about this finding
    SUPPORTING_ONLY  a clinical finding that no clause names (evidence only)
"""

import re

from .adapters import document_key
from .matching import best_match, best_match_quality
from .text_utils import parse_date, tokens, waiting_period_end

EXCEPTION_WORDS = re.compile(r"\b(except|unless|other than|save for|provided that|subject to)\b", re.I)
NEGATION_WORDS = re.compile(
    r"\b(not|no|never|none|nil|cannot|nor|neither|exclude[sd]?|exclusions?|except|unless|without"
    r"|denied|denies|deny|ineligible|non-(?:covered|payable|admissible|reimbursable))\b|n't\b",
    re.I,
)
# "not excluded", "no exclusion applies": two negatives, so the meaning is easy to misread
DOUBLE_NEGATIVE = re.compile(
    r"\b(?:not|no|never|without)\b\W+(?:\w+\W+){0,2}?(?:excluded|exclusions?|excluding)\b", re.I
)
# coverage that only applies when something else is true
CONDITIONAL_COVERAGE = re.compile(
    r"\b(provided that|only if|only when|only after|only in case|on condition|conditional)\b", re.I
)
INPATIENT_WORDS = ("hospitalis", "hospitaliz", "in-patient", "inpatient")
INVESTIGATION_WORDS = {
    "ray",
    "scan",
    "ct",
    "mri",
    "ecg",
    "ultrasound",
    "usg",
    "biometry",
    "cbc",
    "test",
    "culture",
    "laboratory",
    "lab",
    "count",
}

# Documents a policy may ask for: words in the clause, and words in file names.
# label: (words in the policy clause, words in a file name, words found inside such a document)
DOCUMENT_TYPES = {
    "discharge summary": (
        ["discharge summary"],
        {"discharge"},
        ["discharge summary", "date of discharge", "discharged", "discharge advice"],
    ),
    "investigation report": (
        ["investigation", "laboratory", "lab report"],
        {"lab", "usg", "biometry", "investigation", "radiology", "mri", "xray", "ecg", "pathology"},
        ["investigation", "laboratory", "lab report", "impression", "ultrasound", "usg", "biometry"]
        + ["x-ray", "xray", "mri", "ecg", "pathology", "haemoglobin", "hemoglobin", "reference range"],
    ),
    "hospital bill": (
        ["bill", "invoice"],
        {"bill", "invoice", "receipt"},
        ["bill", "invoice", "receipt", "total amount", "charges", "amount payable"],
    ),
    "prescription": (["prescription"], {"prescription"}, ["prescription", "rx", "tablet", "dosage"]),
    "doctor's certificate": (["certificate"], {"certificate"}, ["certificate", "certify", "certified"]),
    "claim form": (["claim form"], {"claim"}, ["claim form", "claim no", "claim number", "claimant"]),
}


def clause_text(clause):
    return clause.get("exact_text") or clause.get("normalized_text") or ""


def clause_ref(clause):
    """Short pointer back to the policy wording."""
    return {
        "clause_id": clause.get("clause_id"),
        "clause_number": clause.get("clause_number"),
        "category": clause.get("primary_category"),
        "page_start": clause.get("page_start"),
        "page_end": clause.get("page_end"),
        "text": clause_text(clause),
    }


def is_investigation(name):
    """Tests such as X-ray or CBC are evidence, not a treatment to cover."""
    return bool(tokens(name) & INVESTIGATION_WORDS)


def plain_text(clause):
    """Clause text with curly apostrophes made plain, so "isn’t" is read like "isn't"."""
    return clause_text(clause).replace("\u2019", "'")


def is_negated(clause):
    """True when the clause limits or denies what it says (Team 1 negations or wording)."""
    attributes = clause.get("attributes") or {}
    return bool(attributes.get("negations")) or bool(NEGATION_WORDS.search(plain_text(clause)))


def is_conditional(clause):
    """True when coverage depends on a condition (provided that, only if, ...)."""
    return bool(CONDITIONAL_COVERAGE.search(plain_text(clause)))


def is_general_inpatient_coverage(clause):
    """A plain, un-negated coverage clause about in-patient hospitalisation."""
    text = clause_text(clause).lower()
    return (
        clause.get("primary_category") == "COVERAGE"
        and any(word in text for word in INPATIENT_WORDS)
        and not is_negated(clause)
        and not is_conditional(clause)
    )


def check_waiting_period(clause, admission_date, policy_start):
    """Compare the end of the waiting period with the admission date."""
    duration = (clause.get("attributes") or {}).get("duration") or clause_text(clause)
    if policy_start is None or admission_date is None:
        return {
            "status": "NEEDS_REVIEW",
            "reason": "Policy start date or admission date is missing, "
            "so the waiting period cannot be checked.",
        }
    eligible_from = waiting_period_end(policy_start, duration)
    if eligible_from is None:
        return {"status": "NEEDS_REVIEW", "reason": "Waiting period length could not be read."}
    if admission_date < eligible_from:
        return {
            "status": "CONFLICT",
            "reason": f"Admitted on {admission_date}, before the waiting period " f"ends on {eligible_from}.",
        }
    return {
        "status": "OK",
        "reason": f"Waiting period ended on {eligible_from}; admission was after it.",
    }


def check_exclusion(clause, exception_clauses=()):
    """An exclusion blocks the finding, unless an exception or double negative is involved."""
    attributes = clause.get("attributes") or {}
    if DOUBLE_NEGATIVE.search(plain_text(clause)):
        return {
            "status": "NEEDS_REVIEW",
            "reason": "Exclusion wording contains a double negative; a person must read it.",
        }
    if exception_clauses:
        return {
            "status": "NEEDS_REVIEW",
            "reason": "A separate exception clause may restore cover; a person must check it.",
        }
    if attributes.get("exceptions") or EXCEPTION_WORDS.search(clause_text(clause)):
        return {
            "status": "NEEDS_REVIEW",
            "reason": "Exclusion has an exception or condition; a person must check it.",
        }
    return {"status": "CONFLICT", "reason": "An exclusion clause applies to this finding."}


def is_pre_existing(names, pre_existing_conditions):
    """True when the case says one of these names is a pre-existing condition."""
    return any(
        best_match_quality([name], condition) == "strong"
        for name in names
        for condition in pre_existing_conditions or []
    )


def assess_finding(finding, clauses, context, related_names=(), allow_general=True):
    """Decide the status of one diagnosis, procedure or clinical finding.

    related_names: names of the conditions a procedure treats, so a procedure
        is checked against the same clauses as its diagnosis.
    allow_general: lets the general in-patient benefit support the finding.
    context: admission_date, policy_start (dates), has_stay (bool) and
        pre_existing_conditions (list of names, or None when not stated).
    """
    names = [finding["name"], *related_names]
    flagged = is_pre_existing(names, context["pre_existing_conditions"])
    reasons, statuses, used, coverage = [], [], [], []
    exception_clauses = [
        c
        for c in clauses
        if c.get("primary_category") == "EXCEPTION" and best_match_quality(names, clause_text(c))
    ]

    for clause in clauses:
        category = clause.get("primary_category")
        if category not in ("COVERAGE", "EXCLUSION", "WAITING_PERIOD"):
            continue
        pre_existing_wait = category == "WAITING_PERIOD" and "pre-existing" in clause_text(clause).lower()
        if pre_existing_wait:
            if not flagged:
                continue  # only applies to conditions known to be pre-existing
            quality, matched_on = "strong", ["pre-existing"]
        else:
            quality, matched_on = best_match(names, clause_text(clause))
            if quality is None or (quality == "weak" and category == "COVERAGE"):
                continue  # not about this finding; a weak coverage match proves nothing

        reference = clause_ref(clause)
        reference["match"] = quality
        reference["matched_on"] = matched_on
        used.append(reference)

        if category == "COVERAGE":
            if is_negated(clause):
                statuses.append("NEEDS_REVIEW")
                reasons.append("Coverage clause contains a negation or limit; a person must read it.")
            elif is_conditional(clause):
                statuses.append("NEEDS_REVIEW")
                reasons.append("Coverage depends on a condition (for example 'provided that'); check it.")
            else:
                coverage.append(clause)
        elif quality == "weak":
            statuses.append("NEEDS_REVIEW")
            reasons.append(
                "Clause may be about a different or more specific condition; a person must check it."
            )
        elif category == "EXCLUSION":
            result = check_exclusion(clause, exception_clauses)
            statuses.append(result["status"])
            reasons.append(result["reason"])
        else:
            result = check_waiting_period(clause, context["admission_date"], context["policy_start"])
            statuses.append(result["status"])
            reasons.append(result["reason"])

    basis = "specific"
    if not coverage and allow_general and context["has_stay"]:
        general = [c for c in clauses if is_general_inpatient_coverage(c)]
        if general:
            coverage = general[:1]
            used.append({**clause_ref(general[0]), "match": "general", "matched_on": []})
            basis = "general_inpatient"

    if "CONFLICT" in statuses:
        status = "CONFLICT"
    elif "NEEDS_REVIEW" in statuses:
        status = "NEEDS_REVIEW"
    elif coverage:
        status = "SUPPORTED"
        reasons.append(
            "Covered under the general in-patient hospitalisation benefit."
            if basis == "general_inpatient"
            else "A coverage clause names this condition or treatment."
        )
    elif used:
        status = "NEEDS_REVIEW"
        reasons.append("Related clauses were found but none confirms coverage.")
    elif finding["type"] == "finding":
        status = "SUPPORTING_ONLY"
        reasons.append("Clinical finding used as supporting evidence; no clause names it.")
    else:
        status = "NO_POLICY_MATCH"
        reasons.append("No approved policy clause is about this finding.")

    return {
        "status": status,
        "basis": basis if status == "SUPPORTED" else None,
        "reasons": reasons,
        "clauses": used,
    }


def _document_kind(name, text, file_words, text_words):
    """ "yes", "unconfirmed" (the name fits, the text does not) or "no" for one document."""
    by_name = bool(file_words & tokens(name))
    readable = isinstance(text, str) and text.strip()
    by_text = bool(readable) and any(word in text.lower() for word in text_words)
    if by_text or (by_name and not readable):  # no text to look at: trust the name
        return "yes"
    return "unconfirmed" if by_name else "no"


def check_documents(clauses, document_names, masked_index=None):
    """Compare the documents the policy asks for with the documents in the case.

    A document counts when its file name fits and its text (if known) agrees, or when its
    text shows the right kind of document under any file name. A name alone is not enough
    when the text says otherwise.
    """
    masked_index = masked_index or {}
    missing, seen = [], set()
    for clause in clauses:
        if clause.get("primary_category") != "DOCUMENT_REQUIREMENT":
            continue
        text = clause_text(clause).lower()
        for label, (clause_words, file_words, text_words) in DOCUMENT_TYPES.items():
            if label in seen or not any(word in text for word in clause_words):
                continue
            kinds = [
                _document_kind(name, masked_index.get(document_key(name)), file_words, text_words)
                for name in document_names
            ]
            if "yes" in kinds:
                continue
            seen.add(label)
            why = "Required by the policy but not found among the case documents."
            if "unconfirmed" in kinds:
                why = f"A file name suggests a {label}, but the text of that document does not look like one."
            missing.append({"item": label, "why": why, "source": "policy", "clause": clause_ref(clause)})
    return missing


def check_case_level(clauses, context):
    """Missing-evidence checks that apply to the whole case."""
    missing = []

    preauth = [c for c in clauses if c.get("primary_category") == "PREAUTHORIZATION"]
    if preauth and not context.get("preauthorization_number"):
        missing.append(
            {
                "item": "pre-authorization reference",
                "why": "The policy asks for prior approval; no reference is on the case.",
                "source": "policy",
                "clause": clause_ref(preauth[0]),
            }
        )

    waiting = [c for c in clauses if c.get("primary_category") == "WAITING_PERIOD"]
    if waiting and not parse_date(context.get("policy_start_date")):
        missing.append(
            {
                "item": "policy start date",
                "why": "Needed to check waiting periods against the admission date.",
                "source": "policy",
                "clause": clause_ref(waiting[0]),
            }
        )

    pre_existing = [
        c
        for c in clauses
        if c.get("primary_category") in ("PRE_EXISTING_DISEASE", "WAITING_PERIOD")
        and "pre-existing" in clause_text(c).lower()
    ]
    if pre_existing and context.get("pre_existing_conditions") is None:
        missing.append(
            {
                "item": "pre-existing condition history",
                "why": "The policy treats pre-existing diseases differently; "
                "the case does not say whether the diagnosis is one.",
                "source": "policy",
                "clause": clause_ref(pre_existing[0]),
            }
        )
    return missing
