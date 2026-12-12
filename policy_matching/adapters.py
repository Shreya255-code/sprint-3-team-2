"""Bring the output of earlier sprints into one simple patient shape.

Common patient shape used by the engine:

    {
      "case_id": "SP-02-001",
      "admission_date": "2024-11-05" | None,
      "discharge_date": "2024-11-12" | None,
      "findings": [
        {"type": "diagnosis" | "procedure" | "finding",
         "name": "...", "event_date": "..." | None,
         "evidence": [{"file_name": "file.pdf", "page_number": 1 | None, "quote": "...",
                       plus citation_id, document_id, page_url, regions when known}]}
      ],
      "documents": ["file names in the case"],
      "case_context": {...optional...}
    }

Two inputs are understood:
  * Sprint 1 case output   (diagnoses / procedures / documents / case_number)
  * clinical_facts format  (clinical_facts with citations / documents)
"""

import re

from .text_utils import tokens

CODE_AT_END = re.compile(r"\s*\(\s*[A-Z]{2}\d{3}[A-Z]?\s*\)\s*$")
CATEGORY_TYPES = {"DIAGNOSIS": "diagnosis", "PROCEDURE": "procedure"}


def clean_name(name):
    """Remove a trailing package code such as '(SE020A)' and extra spaces."""
    return " ".join(CODE_AT_END.sub("", name or "").split())


def name_key(name):
    return clean_name(name).lower()


def document_key(file_name):
    """Compare file names loosely: ignore case and a '_1_' copy suffix."""
    return re.sub(r"_\d+_(?=\.[a-z0-9]+$)", "", (file_name or "").strip().lower())


def _add_evidence(finding, file_name, page_number, quote, **extra):
    """Store one citation in the same shape as the clinical_facts citations."""
    if not file_name and not quote:
        return
    entry = {"file_name": file_name, "page_number": page_number, "quote": quote}
    entry.update({key: value for key, value in extra.items() if value})
    if entry not in finding["evidence"]:
        finding["evidence"].append(entry)


def _from_case_summary(data):
    """Sprint 1 case output: one list of diagnoses and one of procedures."""
    findings = []
    for kind, key in (("diagnosis", "diagnoses"), ("procedure", "procedures")):
        merged = {}
        for item in data.get(key) or []:
            if not clean_name(item.get("name")):
                continue
            entry = merged.setdefault(
                name_key(item["name"]),
                {"type": kind, "name": clean_name(item["name"]), "event_date": None, "evidence": []},
            )
            entry["event_date"] = entry["event_date"] or item.get("event_date")
            for document in item.get("source_documents") or [None]:
                _add_evidence(entry, document, None, item.get("source_text"))
        findings += list(merged.values())

    documents = [d["file_name"] for d in data.get("documents") or [] if d.get("file_name")]
    if not documents:
        documents = sorted({e["file_name"] for f in findings for e in f["evidence"] if e["file_name"]})
    return findings, documents


def _from_clinical_facts(data):
    """Facts with page-level citations (document, page, quote, regions)."""
    findings = []
    for fact in data.get("clinical_facts") or []:
        if not clean_name(fact.get("name")):
            continue
        finding = {
            "fact_id": fact.get("fact_id"),
            "type": CATEGORY_TYPES.get((fact.get("category") or "").upper(), "finding"),
            "name": clean_name(fact["name"]),
            "event_date": fact.get("event_date"),
            "evidence": [],
        }
        for citation in fact.get("citations") or []:
            _add_evidence(
                finding,
                citation.get("file_name"),
                citation.get("page_number"),
                citation.get("quote"),
                citation_id=citation.get("citation_id"),
                document_id=citation.get("document_id"),
                page_url=citation.get("page_url"),
                regions=citation.get("regions"),
            )
        if not finding["evidence"]:
            _add_evidence(finding, None, None, fact.get("source_text"))
        findings.append(finding)
    documents = [d["file_name"] for d in data.get("documents") or [] if d.get("file_name")]
    return findings, documents


def normalize_case(data):
    """Return the common patient shape for either supported input."""
    if "clinical_facts" in data:
        findings, documents = _from_clinical_facts(data)
    else:
        findings, documents = _from_case_summary(data)
    return {
        "case_id": data.get("case_number") or data.get("case_id"),
        "admission_date": data.get("admission_date"),
        "discharge_date": data.get("discharge_date"),
        "findings": findings,
        "documents": documents,
        "case_context": dict(data.get("case_context") or {}),
    }


def masked_text_index(masked_output):
    """{normalised file name: masked text} from the PII shield's masked_output.json."""
    index = {}
    for document in (masked_output or {}).get("documents") or []:
        index[document_key(document.get("source_file"))] = document.get("masked_text") or ""
    return index


def package_for_case(package_output, case_id):
    """Find this case in Sprint 2 Team 2's package-matching output (a list)."""
    for row in package_output or []:
        if case_id in (row.get("case_id"), row.get("case_number")):
            return row
    return None


def quote_in_text(quote, text):
    """True when most of the quote's words appear in the text.

    Masking and OCR change a few words, so an exact match would be too strict.
    """
    wanted = tokens(quote)
    if not wanted:
        return False
    return len(wanted & tokens(text)) / len(wanted) >= 0.8
