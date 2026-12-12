# Sprint 3, Team 2: Evidence-to-Policy Matching

Compares a patient's clinical evidence with the approved policy clauses from Sprint 3 Team 1, and reports what is supported, what conflicts, and what evidence is missing.

```
Sprint 1  OCR -> PII mask -> clinical extraction  ->  case JSON (diagnoses, procedures, dates, source documents)
Sprint 2  package matching (Team 2)               ->  package code + missing documents
Sprint 2  PII shield (masked_output.json)         ->  masked document text (to verify quotes)
Sprint 3  Team 1 policy engine                    ->  approved clauses   GET /api/policy/v1/integrations/team2/clauses/
                                   |
                           THIS MATCHER (decision support only)
                                   |
        per-finding status with policy page + document page evidence,
        mismatches, missing evidence, overall status
```

It never approves or rejects a claim. Every result points to the policy clause and to the source document (and page) so a person can check it.

## Run

```bash
# all six synthetic cases, offline
python run_match.py sample_data/sprint1_cases --clauses sample_data/policy_clauses.json \
    --context sample_data/case_context.json --masked sample_data/masked_text.json \
    --package ../sprint-2-team2/sprint2_package_matching_output.json

# one case, live clauses from the Django backend (needs RFI_API_KEY in the environment)
python run_match.py sample_data/sprint1_cases/SP-02-001.json --api http://127.0.0.1:8000 \
    --insurer "ICICI Lombard General Insurance Company Limited" --product Elevate

python run_match.py ... --json        # machine-readable output
python -m pytest -q tests             # or: python -m pytest -q sprint-3-team2/tests from the repo root
```

In live mode the case's admission date is sent as `applicable_date`, and all pages of approved clauses are read.

## Inputs

| Input | Source | Required |
|---|---|---|
| Patient case JSON (file or folder) | Sprint 1 case output (`diagnoses`, `procedures`, `documents`, `case_number`, dates) **or** the `clinical_facts` format with page citations | yes |
| Clauses | Team 1 API, or a JSON list of the same objects | yes |
| `--context` | `{case id: {policy_start_date, pre_existing_conditions, preauthorization_number}}`. Not in Sprint 1 output, so it must be supplied. `pre_existing_conditions: []` means "none", leave it out if unknown | recommended |
| `--package` | Sprint 2 Team 2 `sprint2_package_matching_output.json` | optional |
| `--masked` | PII shield `masked_output.json` | optional |

Both case formats are turned into one shape by `policy_matching/adapters.py`. Duplicate findings from several documents are merged and keep every document (and page, if known) as evidence, in the same citation shape as the `clinical_facts` input (`citation_id`, `document_id`, `file_name`, `page_number`, `page_url`, `quote`, `regions`); package codes such as `(SE020A)` are stripped from names.

## What it checks

| Check | Result |
|---|---|
| A `COVERAGE` clause names the condition or treatment | `SUPPORTED` (basis `specific`) |
| Admission and discharge dates exist and the policy has a general in-patient benefit | `SUPPORTED` (basis `general_inpatient`) |
| An `EXCLUSION` names it | `CONFLICT`, or `NEEDS_REVIEW` if the clause says "except / unless / subject to" |
| A `WAITING_PERIOD` names it (or it is a flagged pre-existing condition) | `CONFLICT` if admitted before policy start + period; `NEEDS_REVIEW` if dates are missing |
| A procedure | checked against the same clauses as the diagnoses of the case |
| Nothing in the policy names it | `NO_POLICY_MATCH` |
| Tests and scans (X-ray, CBC, biometry) | `INVESTIGATION_SKIPPED` (evidence, not a benefit) |
| Clinical findings (`CLINICAL_FINDING`) | checked for exclusions/waiting periods, else `SUPPORTING_ONLY` |
| Evidence strength | `CORROBORATED` (2+ documents), `SINGLE_SOURCE`, `NO_SOURCE_DOCUMENT`, `NO_EVIDENCE` |

**Mismatches** (inside the evidence): discharge before admission, a dated procedure outside the stay, a quote that is not in the masked text of its document (80% word overlap, because masking and OCR change a few words).

**Missing evidence**: no diagnosis, admission date or source text; policy start date; pre-authorization reference; pre-existing history; documents the policy requires but the case lacks (a lab, USG or biometry file counts as an investigation report); and every missing document or non-`MATCHED` status reported by Sprint 2.

Overall status, in priority order: `NO_APPROVED_POLICY_CLAUSES`, `INSUFFICIENT_PATIENT_EVIDENCE`, `CONFLICT_FOUND`, `NEEDS_REVIEW` (review findings, unmatched findings or mismatches), `EVIDENCE_INCOMPLETE`, `SUPPORTS_COVERAGE`. Only `APPROVED` clauses are used.

## Layout

```
policy_matching/text_utils.py   keyword, duration and date helpers
policy_matching/adapters.py     Sprint 1 / clinical_facts / Sprint 2 / PII shield inputs -> common shape
policy_matching/rules.py        per-finding rules and policy document checks
policy_matching/evidence.py     evidence strength, quote verification, mismatches, patient gaps
policy_matching/engine.py       match_case(patient, clauses, masked_index, package)
policy_matching/report.py       readable text report
run_match.py                    command-line runner (offline or live API)
sample_data/                    your synthetic Sprint 1 cases, trimmed masked text, synthetic clauses and context
tests/test_matching.py          27 tests
```

## Sample results

| Case | Result | Why |
|---|---|---|
| SP-02-001 cataract | `CONFLICT_FOUND` | admitted 2024-11-05, 24-month waiting period ends 2025-12-01 |
| SP-02-002 hernia | `EVIDENCE_INCOMPLETE` | covered; hospital bill and Sprint 2 documents missing |
| SP-02-003 appendicitis | `EVIDENCE_INCOMPLETE` | covered; no policy start date, pre-auth, bill |
| SP-02-004 gallstones | `EVIDENCE_INCOMPLETE` | covered; hospital bill and Sprint 2 documents missing |
| SP-02-005 hip fracture | `EVIDENCE_INCOMPLETE` | covered; hospital bill and Sprint 2 documents missing |
| P01-DEMO-001 disc herniation | `NEEDS_REVIEW` | exclusion with an exception; no admission date |

## Limits

- **The sample clauses are synthetic.** The patients are from the PMJAY synthetic set; Team 1's real policy is ICICI Elevate (private insurance) and its clauses are `PENDING` until a reviewer approves them, so the live API returns nothing yet. `sample_data/policy_clauses.json` and `case_context.json` are written to exercise every rule, not real wording or real policy dates.
- Matching is keyword based. It misses synonyms and spelling variants ("appendicectomy" vs "appendectomy") and can over-match a shared word. An unmatched finding becomes `NO_POLICY_MATCH` for a person to read, never a silent pass.
- Document names are matched by file-name words only; the content of a document is not read.
- Age, sum insured, sub-limits, co-payment, room-rent limits and package-specific policy rules are not evaluated.
- Thresholds and rules are not validated against labelled claims, so no accuracy figure can be claimed.
