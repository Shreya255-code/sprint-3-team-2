"""Write a match result in the clinical_facts format the case came in.

The original case is kept as it was (case_number, hospital, clinical_facts, documents)
and the decision is added next to the data it belongs to:

  clinical_facts[].policy_match         status, evidence strength, reasons, matched clauses
  clinical_facts[].citations[]          the same citation plus verified, quote_match, issues, warnings
  policy_verification                   overall status, mismatches, missing evidence, warnings
"""

import copy

from .adapters import clean_name, document_key

FACT_CATEGORIES = {"diagnosis": "DIAGNOSIS", "procedure": "PROCEDURE", "finding": "CLINICAL_FINDING"}
CITATION_CHECKS = ("verified", "quote_match", "issues", "warnings")


def _words(text):
    return " ".join((text or "").lower().split())


def _citation_key(citation):
    return (
        document_key(citation.get("file_name")),
        citation.get("page_number"),
        _words(citation.get("quote")),
    )


def _policy_match(finding):
    return {
        "status": finding["status"],
        "evidence_strength": finding["evidence_strength"],
        "basis": finding["basis"],
        "reasons": finding["reasons"],
        "clauses": finding["clauses"],
    }


def _checks(entry):
    return {name: entry.get(name) for name in CITATION_CHECKS}


def _case_level(result):
    return {
        "overall_status": result["overall_status"],
        "package": result["package"],
        "mismatches": result["mismatches"],
        "missing_evidence": result["missing_evidence"],
        "warnings": result["warnings"],
        "approved_clauses_used": result["approved_clauses_used"],
        "unapproved_clauses_ignored": result["unapproved_clauses_ignored"],
        "note": result["note"],
    }


def _add_checks(citations, evidence):
    """Copy the checks onto each original citation (found by citation id, else by file, page, quote)."""
    by_id = {e["citation_id"]: e for e in evidence if e.get("citation_id")}
    by_key = {_citation_key(e): e for e in evidence}
    for citation in citations:
        entry = by_id.get(citation.get("citation_id")) or by_key.get(_citation_key(citation))
        citation.update(_checks(entry or {}))


def export_clinical_facts(raw_case, result):
    """The result as the original clinical_facts case plus the policy decision."""
    if "clinical_facts" not in raw_case:
        return _from_summary(raw_case, result)
    output = copy.deepcopy(raw_case)
    named = [fact for fact in output["clinical_facts"] if clean_name(fact.get("name"))]
    if len(named) != len(result["findings"]):  # cannot happen: both come from the same list
        raise ValueError("the result does not belong to this case")
    for fact, finding in zip(named, result["findings"]):
        fact["policy_match"] = _policy_match(finding)
        _add_checks(fact.get("citations") or [], finding["evidence"])
    output["policy_verification"] = _case_level(result)
    return output


def _from_summary(raw_case, result):
    """Sprint 1 case-summary input has no facts list, so build one from the findings."""
    facts = []
    for number, finding in enumerate(result["findings"], start=1):
        citations = [
            {key: entry[key] for key in ("file_name", "page_number", "quote")} | _checks(entry)
            for entry in finding["evidence"]
        ]
        facts.append(
            {
                "fact_id": finding.get("fact_id") or f"F-{number:03d}",
                "category": FACT_CATEGORIES.get(finding["type"], "CLINICAL_FINDING"),
                "name": finding["name"],
                "event_date": finding.get("event_date"),
                "citations": citations,
                "policy_match": _policy_match(finding),
            }
        )
    output = {"case_number": result["case_id"]}
    for key in ("admission_date", "discharge_date"):
        if raw_case.get(key):
            output[key] = raw_case[key]
    output["clinical_facts"] = facts
    output["documents"] = copy.deepcopy(raw_case.get("documents") or [])
    output["policy_verification"] = _case_level(result)
    return output
