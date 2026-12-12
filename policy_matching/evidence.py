"""Checks on the patient evidence itself (before any policy is involved)."""

from .adapters import document_key, quote_in_text
from .text_utils import parse_date


def evidence_strength(finding):
    """How many different documents support this finding."""
    documents = {document_key(e["file_name"]) for e in finding["evidence"] if e.get("file_name")}
    if len(documents) >= 2:
        return "CORROBORATED"
    if len(documents) == 1:
        return "SINGLE_SOURCE"
    return "NO_SOURCE_DOCUMENT" if finding["evidence"] else "NO_EVIDENCE"


def verify_quotes(finding, masked_index):
    """Mark each quote True/False if it is in the document's masked text, None if unknown."""
    for entry in finding["evidence"]:
        text = masked_index.get(document_key(entry.get("file_name")))
        if not masked_index or text is None or not entry.get("quote"):
            entry["verified"] = None
        else:
            entry["verified"] = quote_in_text(entry["quote"], text)


def find_mismatches(patient):
    """Contradictions inside the patient evidence."""
    mismatches = []
    dates = [
        ("admission date", patient.get("admission_date")),
        ("discharge date", patient.get("discharge_date")),
    ]
    dates += [("policy start date", (patient.get("case_context") or {}).get("policy_start_date"))]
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
    for finding in patient["findings"]:
        for entry in finding["evidence"]:
            if entry.get("verified") is False:
                mismatches.append(
                    {
                        "item": finding["name"],
                        "detail": f"Quote not found in the masked text of {entry['file_name']}.",
                    }
                )
    return mismatches


def check_patient_evidence(patient):
    """List what the patient record itself is missing."""
    missing = []
    kinds = {f["type"] for f in patient["findings"]}
    if "diagnosis" not in kinds:
        missing.append({"item": "diagnosis", "why": "No diagnosis was extracted.", "source": "patient"})
    if not patient.get("admission_date"):
        missing.append(
            {"item": "admission date", "why": "Needed for waiting-period checks.", "source": "patient"}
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
