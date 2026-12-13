"""Match one patient's clinical evidence with approved policy clauses.

match_case(patient, clauses, masked_index=None, package=None)

  patient       normalised case from adapters.normalize_case()
  clauses       clause dicts as returned by the policy clause API
  masked_index  optional {file name: masked text} to verify evidence quotes
  package       optional Sprint 2 package-matching row for this case

This is decision support. It never approves or rejects a claim by itself.
"""

import copy

from . import evidence
from .adapters import InvalidInputError
from .rules import (
    assess_finding,
    check_case_level,
    check_documents,
    is_investigation,
)
from .text_utils import parse_date

NOTE = (
    "Decision support only. A person must review every result against the policy "
    "wording before any claim decision."
)


def split_clauses(clauses):
    """Only APPROVED clauses may be used; the rest are counted and ignored."""
    if not isinstance(clauses, list) or not all(isinstance(c, dict) for c in clauses):
        raise InvalidInputError("clauses must be a list of clause objects.")
    approved = [c for c in clauses if c.get("review_status") == "APPROVED"]
    return approved, len(clauses) - len(approved)


def package_summary(package):
    """Keep the Sprint 2 result and turn its missing documents into missing evidence."""
    if not package:
        return None, []
    match = package.get("package_match") or {}
    completeness = package.get("completeness") or {}
    missing = []
    if match.get("status") != "MATCHED":
        missing.append(
            {
                "item": "package match",
                "why": f"Sprint 2 package status is {match.get('status')}.",
                "source": "sprint2_package",
            }
        )
    for requirement in completeness.get("requirements") or []:
        if requirement.get("status") == "MISSING":
            missing.append(
                {
                    "item": requirement.get("document_name"),
                    "why": requirement.get("reason") or "Missing from the case documents.",
                    "source": "sprint2_package",
                    "reference": requirement.get("source_reference"),
                }
            )
    summary = {
        "status": match.get("status"),
        "package_code": match.get("selected_package_code"),
        "completeness": completeness.get("status"),
    }
    return summary, missing


def overall_status(approved, patient, statuses, mismatches, missing):
    diagnoses = [f for f in patient["findings"] if f["type"] == "diagnosis"]
    if not approved:
        return "NO_APPROVED_POLICY_CLAUSES"
    if not diagnoses:
        return "INSUFFICIENT_PATIENT_EVIDENCE"
    if "CONFLICT" in statuses:
        return "CONFLICT_FOUND"
    if statuses & {"NEEDS_REVIEW", "NO_POLICY_MATCH"} or mismatches:
        return "NEEDS_REVIEW"
    if missing:
        return "EVIDENCE_INCOMPLETE"
    return "SUPPORTS_COVERAGE"


def match_case(patient, clauses, masked_index=None, package=None):
    patient = copy.deepcopy(patient)  # verification notes go on the copy, never on the caller's data
    approved, ignored = split_clauses(clauses)
    context = patient.get("case_context") or {}
    admission = parse_date(patient.get("admission_date"))
    discharge = parse_date(patient.get("discharge_date"))
    rule_context = {
        "admission_date": admission,
        "policy_start": parse_date(context.get("policy_start_date")),
        "has_stay": bool(admission and discharge and discharge >= admission),
        "pre_existing_conditions": context.get("pre_existing_conditions"),
    }
    diagnosis_names = [f["name"] for f in patient["findings"] if f["type"] == "diagnosis"]
    known_documents = evidence.known_document_keys(patient)

    findings = []
    for finding in patient["findings"]:
        evidence.verify_quotes(finding, masked_index or {})
        if finding["type"] == "procedure" and is_investigation(finding["name"]):
            result = {
                "status": "INVESTIGATION_SKIPPED",
                "basis": None,
                "reasons": ["Tests are supporting evidence, not a benefit to match."],
                "clauses": [],
            }
        else:
            result = assess_finding(
                finding,
                approved,
                rule_context,
                related_names=diagnosis_names if finding["type"] == "procedure" else (),
                allow_general=finding["type"] != "finding",
            )
        strength = evidence.evidence_strength(finding, known_documents)
        if result["status"] == "SUPPORTED" and strength not in evidence.VALID_STRENGTHS:
            result = {
                **result,
                "status": "NEEDS_REVIEW",
                "basis": None,
                "reasons": result["reasons"]
                + [f"Evidence is not reliable enough to support cover ({strength})."],
            }
        findings.append(
            {
                "fact_id": finding.get("fact_id"),
                "type": finding["type"],
                "name": finding["name"],
                "event_date": finding.get("event_date"),
                "evidence_strength": strength,
                "evidence": finding["evidence"],
                **result,
            }
        )

    package_info, package_missing = package_summary(package)
    citation_mismatches, warnings = evidence.annotate_citations(patient, masked_index or {})
    mismatches = (
        evidence.date_mismatches(patient)
        + evidence.document_mismatches(patient, masked_index or {})
        + citation_mismatches
    )
    missing = evidence.check_patient_evidence(patient)
    missing += check_case_level(approved, context)
    usable_documents = [d for d in patient.get("documents") or [] if evidence.is_supported_format(d)]
    missing += check_documents(approved, usable_documents, masked_index)
    missing += package_missing

    statuses = {f["status"] for f in findings}
    return {
        "case_id": patient.get("case_id"),
        "overall_status": overall_status(approved, patient, statuses, mismatches, missing),
        "package": package_info,
        "findings": findings,
        "mismatches": mismatches,
        "warnings": warnings,
        "missing_evidence": missing,
        "approved_clauses_used": len(approved),
        "unapproved_clauses_ignored": ignored,
        "note": NOTE,
    }
