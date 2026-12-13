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


def _blank_to_none(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _page_or_none(item, where):
    """A page number is a whole number of 1 or more (True/False are not page numbers)."""
    page = item.get("page_number")
    if page is not None and (isinstance(page, bool) or not isinstance(page, int) or page < 1):
        raise InvalidInputError(f"{where}.page_number must be a whole number of 1 or more.")
    return page


def _same_evidence(entry, file_name, page_number, quote):
    return (
        document_key(entry["file_name"]) == document_key(file_name)
        and entry["page_number"] == page_number
        and " ".join((entry["quote"] or "").lower().split()) == " ".join((quote or "").lower().split())
    )


def _add_evidence(finding, file_name, page_number, quote, **extra):
    """Store one citation in the same shape as the clinical_facts citations.

    Blank text counts as missing, and the same quote from the same document page
    is stored once, so repeating a citation cannot make evidence look stronger.
    """
    file_name, quote = _blank_to_none(file_name), _blank_to_none(quote)
    if not file_name and not quote:
        return
    if any(_same_evidence(e, file_name, page_number, quote) for e in finding["evidence"]):
        return
    entry = {"file_name": file_name, "page_number": page_number, "quote": quote}
    entry.update({key: value for key, value in extra.items() if value})
    finding["evidence"].append(entry)


def _documents(data):
    """The case's document list: names, details by file, and names listed twice."""
    names, info, duplicates = [], {}, []
    for index, document in enumerate(_list_of_dicts(data, "documents", "case")):
        where = f"case.documents[{index}]"
        file_name = _blank_to_none(_text_or_none(document, "file_name", where))
        if file_name is None:
            raise InvalidInputError(f"{where}.file_name must be non-empty text.")
        key = document_key(file_name)
        if key in info:
            duplicates.append(file_name)
            continue
        page_count = document.get("page_count")
        if page_count is not None and (
            isinstance(page_count, bool) or not isinstance(page_count, int) or page_count < 1
        ):
            raise InvalidInputError(f"{where}.page_count must be a whole number of 1 or more.")
        info[key] = {
            "document_id": document.get("document_id") or document.get("doc_id"),
            "page_count": page_count,
        }
        names.append(file_name)
    return names, info, duplicates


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

    return findings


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
                _page_or_none(citation, cite_where),
                _text_or_none(citation, "quote", cite_where),
                citation_id=citation.get("citation_id"),
                document_id=citation.get("document_id"),
                page_url=citation.get("page_url"),
                regions=citation.get("regions"),
            )
        if not finding["evidence"]:
            _add_evidence(finding, None, None, _text_or_none(fact, "source_text", where))
        findings.append(finding)

    return findings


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
        findings = _from_clinical_facts(data)
    else:
        findings = _from_case_summary(data)
    documents, document_info, duplicates = _documents(data)
    declared = bool(documents)
    if not declared:  # no document list: fall back to the files the evidence names
        documents = sorted({e["file_name"] for f in findings for e in f["evidence"] if e["file_name"]})
    return {
        "case_id": _text_or_none(data, "case_number", "case") or _text_or_none(data, "case_id", "case"),
        "admission_date": _text_or_none(data, "admission_date", "case"),
        "discharge_date": _text_or_none(data, "discharge_date", "case"),
        "findings": findings,
        "documents": documents,
        "documents_declared": declared,
        "document_info": document_info,
        "duplicate_documents": duplicates,
        "case_context": _case_context(data),
    }


# ---------- other sprints' outputs ----------


def masked_text_index(masked_output):
    """{normalised file name: masked text} from the PII shield's masked_output.json."""
    masked_output = _expect_dict({} if masked_output is None else masked_output, "masked output")
    index = {}
    for position, document in enumerate(_list_of_dicts(masked_output, "documents", "masked output")):
        where = f"masked output.documents[{position}]"
        source_file = _blank_to_none(_text_or_none(document, "source_file", where))
        if source_file is None:
            raise InvalidInputError(f"{where}.source_file must be non-empty text.")
        text = document.get("masked_text")
        if not isinstance(text, str):
            raise InvalidInputError(f"{where}.masked_text must be text, got {type(text).__name__}.")
        key = document_key(source_file)
        if key in index and index[key] != text:
            raise InvalidInputError(f"{where}: {source_file} appears twice with different masked text.")
        index[key] = text
    return index


def _case_key(value):
    """A case id compared without case or surrounding spaces; None when missing."""
    text = _blank_to_none(value)
    return text.lower() if text else None


def package_for_case(package_output, case_id):
    """Find this case in Sprint 2 Team 2's package-matching output (a list of rows)."""
    if package_output is None:
        return None
    if not isinstance(package_output, list) or not all(isinstance(row, dict) for row in package_output):
        raise InvalidInputError("package output must be a list of objects.")
    wanted = _case_key(case_id)
    if wanted is None:
        return None  # a case without an id must never match a row without one
    matches = [
        row
        for row in package_output
        if wanted in (_case_key(row.get("case_id")), _case_key(row.get("case_number")))
    ]
    if len(matches) > 1:
        raise InvalidInputError(f"package output has {len(matches)} rows for case {wanted}.")
    return matches[0] if matches else None


SHORT_QUOTE_WORDS = 5  # quotes shorter than this must match exactly
MEANING_WORDS = {"no", "not", "never", "none", "nil", "without", "denied", "absent", "negative", "nor"}


def quote_match(quote, text):
    """How a quote sits in a document's text: "exact", "approximate" or None (not found).

    exact        every word of the quote appears next to each other, in order
    approximate  masking or OCR changed a few words: at least 80% of the words are in
                 order, with a run of at least half the quote. Numbers and words such as
                 "not" or "no" must still be there, because dropping them changes the
                 meaning. Short quotes (under 5 words) cannot be approximate.
    """
    wanted, found = ordered_tokens(CODE_AT_END.sub("", quote or "")), ordered_tokens(text)
    if not wanted or not found:
        return None
    size = len(wanted)
    if any(found[i:][:size] == wanted for i in range(len(found) - size + 1)):
        return "exact"
    if size < SHORT_QUOTE_WORDS:
        return None
    blocks = SequenceMatcher(None, wanted, found, autojunk=False).get_matching_blocks()
    real = [block for block in blocks if block.size]
    in_order = sum(block.size for block in real)
    longest = max(block.size for block in real) if real else 0
    if not (in_order / size >= QUOTE_MIN_MATCH and longest * 2 >= size):
        return None
    # the stretch of the document the quote points at, with one word of margin on each side
    start, end = max(real[0].b - 1, 0), real[-1].b + real[-1].size + 1
    if _meaning_words(wanted) != _meaning_words(found[start:end]):
        return None  # a number or a "not" was added, dropped or changed
    return "approximate"


def _meaning_words(words):
    return sorted(word for word in words if word.isdigit() or word in MEANING_WORDS)


def quote_in_text(quote, text):
    """True when the quote is found in the text, exactly or approximately (same word order)."""
    return quote_match(quote, text) is not None
