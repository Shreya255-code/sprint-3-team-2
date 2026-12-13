"""Shared test helpers: load the sample data, build cases and clauses, run the matcher."""

import copy
import json
from pathlib import Path

from policy_matching import masked_text_index, match_case, normalize_case, package_for_case

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "sample_data"
PACKAGES = DATA / "sprint2_package_matching_output.json"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


CLAUSES = load(DATA / "policy_clauses.json")
CONTEXT = load(DATA / "case_context.json")
MASKED = masked_text_index(load(DATA / "masked_text.json"))
PACKAGE_ROWS = load(PACKAGES)


def case(case_id):
    """A sample case, normalised, with its policy context attached."""
    patient = normalize_case(load(DATA / "sprint1_cases" / f"{case_id}.json"))
    patient["case_context"] = copy.deepcopy(CONTEXT.get(case_id, {}))
    return patient


def run(case_id, clauses=CLAUSES, masked=MASKED, package=True):
    patient = case(case_id)
    row = package_for_case(PACKAGE_ROWS, case_id) if package else None
    return match_case(patient, clauses, masked, row)


def finding(result, name_part):
    return next(f for f in result["findings"] if name_part in f["name"].lower())


def missing_items(result):
    return {m["item"] for m in result["missing_evidence"]}


def mismatch_text(result):
    return " | ".join(f"{m['item']}: {m['detail']}" for m in result["mismatches"])


def clause(clause_id, category, text, attributes=None, status="APPROVED"):
    """A policy clause in the shape of the Team 1 API."""
    return {
        "clause_id": clause_id,
        "clause_number": clause_id,
        "primary_category": category,
        "review_status": status,
        "exact_text": text,
        "normalized_text": text,
        "page_start": 1,
        "page_end": 1,
        "attributes": attributes or {},
    }


def appendicitis_case():
    return case("SP-02-003")


def simple_patient(diagnosis="Cataract", documents=("Discharge_Summary.pdf", "Lab_Report.png"), **overrides):
    """A small hand-made case: one diagnosis with one valid citation, a 3-day stay."""
    quote = f"Diagnosis: {diagnosis}"
    first = documents[0] if documents else None
    patient = {
        "case_id": "T-001",
        "admission_date": "2025-03-01",
        "discharge_date": "2025-03-04",
        "findings": [
            {
                "fact_id": None,
                "type": "diagnosis",
                "name": diagnosis,
                "event_date": "2025-03-02",
                "evidence": [{"file_name": first, "page_number": 1, "quote": quote}],
            }
        ],
        "documents": list(documents),
        "documents_declared": True,
        "document_info": {},
        "duplicate_documents": [],
        "case_context": {"policy_start_date": "2020-01-01", "pre_existing_conditions": []},
    }
    patient.update(overrides)
    return patient
