"""Bring the output of earlier sprints into one simple patient shape.

Common patient shape used by the engine:

    {
      "case_id": "SP-02-001",
      "admission_date": "2024-11-05" | None,
      "discharge_date": "2024-11-12" | None,
      "findings": [
        {"type": "diagnosis" | "procedure" | "finding", "fact_id": "F-001" | None,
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

Anything that is not the expected JSON shape raises InvalidInputError with a
message that says what is wrong and where.
"""

import re
from difflib import SequenceMatcher

from .text_utils import ordered_tokens

CODE_AT_END = re.compile(r"\s*\(\s*[A-Z]{2}\d{3}[A-Z]?\s*\)\s*$")
CATEGORY_TYPES = {"DIAGNOSIS": "diagnosis", "PROCEDURE": "procedure"}
QUOTE_MIN_MATCH = 0.8  # share of the quote's words found, in order, in the document


class InvalidInputError(ValueError):
    """The JSON given to the matcher does not have the expected structure."""


# ---------- structure checks ----------


def _expect_dict(value, where):
    if not isinstance(value, dict):
        raise InvalidInputError(f"{where} must be a JSON object, got {type(value).__name__}.")
    return value


def _list_of_dicts(data, key, where):
    """data[key] as a list of objects; a missing or null key is an empty list."""
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise InvalidInputError(f"{where}.{key} must be a list, got {type(value).__name__}.")
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise InvalidInputError(f"{where}.{key}[{index}] must be an object, got {type(item).__name__}.")
    return value


def _list_of_text(data, key, where):
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise InvalidInputError(f"{where}.{key} must be a list of text values.")
    return value


def _text_or_none(item, key, where):
    value = item.get(key)
    if value is not None and not isinstance(value, str):
        raise InvalidInputError(f"{where}.{key} must be text, got {type(value).__name__}.")
    return value


# ---------- names and evidence ----------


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


# ---------- the two supported case formats ----------


def _from_case_summary(data):
    """Sprint 1 case output: one list of diagnoses and one of procedures."""
    findings = []
    for kind, key in (("diagnosis", "diagnoses"), ("procedure", "procedures")):
        merged = {}
        for index, item in enumerate(_list_of_dicts(data, key, "case")):
            where = f"case.{key}[{index}]"
            name = _text_or_none(item, "name", where)
            if not clean_name(name):
                continue
            entry = merged.setdefault(
                name_key(name),
                {"fact_id": None, "type": kind, "name": clean_name(name), "event_date": None, "evidence": []},
            )
            entry["event_date"] = entry["event_date"] or _text_or_none(item, "event_date", where)
            quote = _text_or_none(item, "source_text", where)
            for file_name in _list_of_text(item, "source_documents", where) or [None]:
                _add_evidence(entry, file_name, None, quote)
        findings += list(merged.values())

    documents = [
        d["file_name"]
        for d in _list_of_dicts(data, "documents", "case")
        if isinstance(d.get("file_name"), str)
    ]
    if not documents:
        documents = sorted({e["file_name"] for f in findings for e in f["evidence"] if e["file_name"]})
    return findings, documents


def _from_clinical_facts(data):
    """Facts with page-level citations (document, page, quote, regions)."""
    findings = []
    for index, fact in enumerate(_list_of_dicts(data, "clinical_facts", "case")):
        where = f"case.clinical_facts[{index}]"
        name = _text_or_none(fact, "name", where)
        if not clean_name(name):
            continue
        category = _text_or_none(fact, "category", where) or ""
        finding = {
            "fact_id": fact.get("fact_id"),
            "type": CATEGORY_TYPES.get(category.upper(), "finding"),
            "name": clean_name(name),
            "event_date": _text_or_none(fact, "event_date", where),
            "evidence": [],
        }
        for number, citation in enumerate(_list_of_dicts(fact, "citations", where)):
            cite_where = f"{where}.citations[{number}]"
            _add_evidence(
                finding,
                _text_or_none(citation, "file_name", cite_where),
                citation.get("page_number"),
                _text_or_none(citation, "quote", cite_where),
                citation_id=citation.get("citation_id"),
                document_id=citation.get("document_id"),
                page_url=citation.get("page_url"),
                regions=citation.get("regions"),
            )
        if not finding["evidence"]:
            _add_evidence(finding, None, None, _text_or_none(fact, "source_text", where))
        findings.append(finding)

    documents = [
        d["file_name"]
        for d in _list_of_dicts(data, "documents", "case")
        if isinstance(d.get("file_name"), str)
    ]
    return findings, documents


def _case_context(data):
    context = data.get("case_context")
    if context is None:
        return {}
    context = _expect_dict(context, "case.case_context")
    conditions = context.get("pre_existing_conditions")
    if conditions is not None and (
        not isinstance(conditions, list) or not all(isinstance(c, str) for c in conditions)
    ):
        raise InvalidInputError("case.case_context.pre_existing_conditions must be a list of text values.")
    if context.get("documents") is not None:
        _list_of_text(context, "documents", "case.case_context")
    return dict(context)


def normalize_case(data):
    """Return the common patient shape for either supported input."""
    data = _expect_dict(data, "case")
    if "clinical_facts" in data:
        findings, documents = _from_clinical_facts(data)
    else:
        findings, documents = _from_case_summary(data)
    return {
        "case_id": _text_or_none(data, "case_number", "case") or _text_or_none(data, "case_id", "case"),
        "admission_date": _text_or_none(data, "admission_date", "case"),
        "discharge_date": _text_or_none(data, "discharge_date", "case"),
        "findings": findings,
        "documents": documents,
        "case_context": _case_context(data),
    }


# ---------- other sprints' outputs ----------


def masked_text_index(masked_output):
    """{normalised file name: masked text} from the PII shield's masked_output.json."""
    masked_output = _expect_dict(masked_output or {}, "masked output")
    index = {}
    for document in _list_of_dicts(masked_output, "documents", "masked output"):
        index[document_key(document.get("source_file"))] = document.get("masked_text") or ""
    return index


def package_for_case(package_output, case_id):
    """Find this case in Sprint 2 Team 2's package-matching output (a list of rows)."""
    if package_output is None:
        return None
    if not isinstance(package_output, list) or not all(isinstance(row, dict) for row in package_output):
        raise InvalidInputError("package output must be a list of objects.")
    for row in package_output:
        if case_id in (row.get("case_id"), row.get("case_number")):
            return row
    return None


def quote_in_text(quote, text):
    """True when the quote's words appear in the text, in the same order.

    Masking and OCR change a few words, so most (not all) words must match, and
    they must keep their order. The same words in a different order do not pass.
    """
    wanted, found = ordered_tokens(quote), ordered_tokens(text)
    if not wanted or not found:
        return False
    blocks = SequenceMatcher(None, wanted, found, autojunk=False).get_matching_blocks()
    in_order = sum(block.size for block in blocks)
    longest = max(block.size for block in blocks)
    return in_order / len(wanted) >= QUOTE_MIN_MATCH and longest * 2 >= len(wanted)
