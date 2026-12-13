"""Checks on the patient evidence itself (before any policy is involved)."""

from pathlib import PurePath

from .adapters import document_key, quote_match
from .matching import best_match_quality
from .text_utils import parse_date

# Same file types the intake stage accepts; anything else was never read by the pipeline.
SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}
VALID_STRENGTHS = ("CORROBORATED", "SINGLE_SOURCE")


def is_supported_format(file_name):
    return PurePath(file_name or "").suffix.lower() in SUPPORTED_EXTENSIONS


def known_document_keys(patient):
    """Keys of the case's own documents, or None when the case did not list any."""
    if not patient.get("documents_declared"):
        return None
    return {document_key(name) for name in patient["documents"]}


def mentions_finding(finding, entry):
    """True when the cited quote talks about this finding at all."""
    return best_match_quality([finding["name"]], entry["quote"]) is not None


def is_valid_evidence(finding, entry, known_documents=None):
    """Evidence may support a decision only if it is real, readable and about the finding."""
    name = entry.get("file_name")
    return bool(
        name
        and entry.get("quote")
        and is_supported_format(name)
        and entry.get("verified") is not False
        and entry.get("quote_match") != "approximate"  # only a person can accept a changed quote
        and (known_documents is None or document_key(name) in known_documents)
        and mentions_finding(finding, entry)
    )


def evidence_strength(finding, known_documents=None):
    """How many different documents give valid evidence for this finding."""
    if not finding["evidence"]:
        return "NO_EVIDENCE"
    if not any(e.get("file_name") for e in finding["evidence"]):
        return "NO_SOURCE_DOCUMENT"
    documents = {
        document_key(e["file_name"])
        for e in finding["evidence"]
        if is_valid_evidence(finding, e, known_documents)
    }
    if len(documents) >= 2:
        return "CORROBORATED"
    return "SINGLE_SOURCE" if documents else "NO_VALID_EVIDENCE"


def verify_quotes(finding, masked_index):
    """Check each quote against the masked text of its document.

    verified     True (found), False (not found), None (no text to check against)
    quote_match  "exact", "approximate", "not_found" or None
    """
    for entry in finding["evidence"]:
        text = masked_index.get(document_key(entry.get("file_name")))
        if not masked_index or text is None or not entry.get("quote"):
            entry["verified"], entry["quote_match"] = None, None
        else:
            found = quote_match(entry["quote"], text)
            entry["verified"], entry["quote_match"] = found is not None, found or "not_found"


def date_mismatches(patient):
    mismatches = []
    dates = [
        ("admission date", patient.get("admission_date")),
        ("discharge date", patient.get("discharge_date")),
        ("policy start date", (patient.get("case_context") or {}).get("policy_start_date")),
    ]
    dates += [(f"date of '{f['name']}'", f.get("event_date")) for f in patient["findings"]]
    for label, value in dates:
        if value and parse_date(value) is None:
            mismatches.append(
                {"item": label, "detail": f"'{value}' is not a valid date (YYYY-MM-DD expected)."}
            )

    admission = parse_date(patient.get("admission_date"))
    discharge = parse_date(patient.get("discharge_date"))
    if admission and discharge and discharge < admission:
        mismatches.append(
            {"item": "stay dates", "detail": f"Discharge {discharge} is before admission {admission}."}
        )
    if admission and discharge and discharge >= admission:
        for finding in patient["findings"]:
            event = parse_date(finding.get("event_date"))
            if event and not admission <= event <= discharge:
                mismatches.append(
                    {
                        "item": finding["name"],
                        "detail": f"Dated {event}, outside the stay {admission} to {discharge}.",
                    }
                )
    return mismatches


def document_mismatches(patient, masked_index):
    mismatches = []
    for name in patient.get("duplicate_documents") or []:
        mismatches.append({"item": name, "detail": "Listed more than once among the case documents."})
    for name in patient["documents"]:
        if not is_supported_format(name):
            mismatches.append(
                {
                    "item": name,
                    "detail": f"Unsupported file type; supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}.",
                }
            )
        text = masked_index.get(document_key(name))
        if text is not None and not text.strip():
            mismatches.append({"item": name, "detail": "The document has no readable text."})
    return mismatches


def citation_checks(patient, finding, entry, masked_index, ids_expected=False):
    """(problems, warnings) for one cited quote.

    ids_expected is True when this case's citations carry document ids (the clinical_facts
    format), so a citation without one is an error and not just an older input format.

    A problem is a contradiction: wrong document, wrong page, wrong text. A warning
    means the citation cannot be checked, or only roughly, so a person should look.
    """
    name = entry.get("file_name")
    known = known_document_keys(patient)
    info = (patient.get("document_info") or {}).get(document_key(name)) or {}
    problems, warnings = [], []

    if not name:
        problems.append("Quote has no source document.")
    else:
        if known is not None and document_key(name) not in known:
            problems.append(f"Cites {name}, which is not among the case documents.")
        if not is_supported_format(name):
            problems.append(f"Cites {name}, an unsupported file type.")
        cited_id, real_id = entry.get("document_id"), info.get("document_id")
        if cited_id and real_id and cited_id != real_id:
            problems.append(f"Citation says {cited_id}, but {name} is {real_id}.")
        elif real_id and not cited_id and ids_expected:
            problems.append(f"Citation has no document id, but {name} is {real_id}.")
        elif cited_id and not real_id and info:
            warnings.append(f"Cannot confirm document id {cited_id}: {name} has no id in the case.")
        page, count = entry.get("page_number"), info.get("page_count")
        if page and count and page > count:
            problems.append(f"Cites page {page} of {name}, which has {count} pages.")
        elif page and not count and info:
            warnings.append(f"Cannot check page {page} of {name}: the page count is unknown.")
        elif not page:
            warnings.append(f"No page number for the quote from {name}.")
        if entry.get("verified") is False:
            empty = not masked_index.get(document_key(name), "x").strip()
            problems.append(
                f"Quote not found in the masked text of {name}"
                + (" (the document has no text)." if empty else ".")
            )
        elif entry.get("quote_match") == "approximate":
            warnings.append(f"Quote only approximately matches the text of {name}; a person should check it.")
        elif entry.get("verified") is None and entry.get("quote"):
            warnings.append(f"Quote from {name} could not be checked: no masked text was given.")
    if entry.get("quote") and not mentions_finding(finding, entry):
        problems.append("Quote does not mention this finding; check who it belongs to.")
    return problems, warnings


def annotate_citations(patient, masked_index):
    """Put `issues` and `warnings` on every cited quote; return the case-level lists."""
    mismatches, warnings = [], []
    ids_expected = any(e.get("document_id") for f in patient["findings"] for e in f["evidence"])
    for finding in patient["findings"]:
        for entry in finding["evidence"]:
            problems, notes = citation_checks(patient, finding, entry, masked_index, ids_expected)
            entry["issues"], entry["warnings"] = problems, notes
            mismatches += [{"item": finding["name"], "detail": text} for text in problems]
            warnings += [{"item": finding["name"], "detail": text} for text in notes]
    return mismatches, warnings


def find_mismatches(patient, masked_index=None):
    """Contradictions and unusable citations inside the patient evidence."""
    masked_index = masked_index or {}
    return (
        date_mismatches(patient)
        + document_mismatches(patient, masked_index)
        + annotate_citations(patient, masked_index)[0]
    )


def check_patient_evidence(patient):
    """List what the patient record itself is missing."""
    missing = []
    if not patient.get("case_id"):
        missing.append(
            {"item": "case id", "why": "The case has no id, so it cannot be traced.", "source": "patient"}
        )
    kinds = {f["type"] for f in patient["findings"]}
    if "diagnosis" not in kinds:
        missing.append({"item": "diagnosis", "why": "No diagnosis was extracted.", "source": "patient"})
    if not patient.get("admission_date"):
        missing.append(
            {"item": "admission date", "why": "Needed for waiting-period checks.", "source": "patient"}
        )
    if not patient.get("discharge_date"):
        missing.append(
            {"item": "discharge date", "why": "Needed to confirm the hospital stay.", "source": "patient"}
        )
    for finding in patient["findings"]:
        if not finding["evidence"]:
            missing.append(
                {
                    "item": f"source text for '{finding['name']}'",
                    "why": "A finding with no supporting text cannot be verified.",
                    "source": "patient",
                }
            )
    return missing
