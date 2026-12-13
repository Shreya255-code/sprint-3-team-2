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
    --package sample_data/sprint2_package_matching_output.json

# one case, live clauses from the Django backend (needs RFI_API_KEY in the environment)
python run_match.py sample_data/sprint1_cases/SP-02-001.json --api http://127.0.0.1:8000 \
    --insurer "ICICI Lombard General Insurance Company Limited" --product Elevate

python run_match.py ... --json        # machine-readable decision report
python run_match.py ... --format facts   # your clinical_facts case, with the decision added (see Output format)
python -m pytest -q                   # all tests (configured by pytest.ini)
```

In live mode the case's admission date is sent as `applicable_date`, and all pages of approved clauses are read.

## Inputs

| Input | Source | Required |
|---|---|---|
| Patient case JSON (file or folder) | Sprint 1 case output (`diagnoses`, `procedures`, `documents`, `case_number`, dates) **or** the `clinical_facts` format with page citations | yes |
| Clauses | Team 1 API, or a JSON list of the same objects | yes |
| `--context` | `{case id: {policy_start_date, pre_existing_conditions, preauthorization_number}}`. Not in Sprint 1 output, so it must be supplied. `pre_existing_conditions: []` means "none", leave it out if unknown | recommended |
| `--package` | Sprint 2 Team 2 package-matching output (a copy is in `sample_data/`) | optional |
| `--masked` | PII shield `masked_output.json` | optional |

Both case formats are turned into one shape by `policy_matching/adapters.py`. Duplicate findings from several documents are merged and keep every document (and page, if known) as evidence, in the same citation shape as the `clinical_facts` input (`citation_id`, `document_id`, `file_name`, `page_number`, `page_url`, `quote`, `regions`); package codes such as `(SE020A)` are stripped from names.

## What it checks

| Check | Result |
|---|---|
| A `COVERAGE` clause names the condition or treatment and says nothing negative | `SUPPORTED` (basis `specific`) |
| A coverage clause with a negation or limit ("not", "except", "unless", Team 1 `negations`) | `NEEDS_REVIEW`; never counted as coverage |
| Admission and discharge dates exist and the policy has a general in-patient benefit that is not negated | `SUPPORTED` (basis `general_inpatient`) |
| An `EXCLUSION` names it | `CONFLICT`, or `NEEDS_REVIEW` if the clause has an exception (wording, or Team 1 `exceptions`) |
| A clause that is only a *weak* match (see below) | `NEEDS_REVIEW` for exclusions and waiting periods; never used as proof of coverage |
| A `WAITING_PERIOD` names it (or it is a flagged pre-existing condition) | `CONFLICT` if admitted before the exact end date (policy start + days, weeks, months or years); `NEEDS_REVIEW` if dates or length are unclear |
| A procedure | checked against the same clauses as the diagnoses of the case |
| Nothing in the policy names it | `NO_POLICY_MATCH` |
| Tests and scans (X-ray, CBC, biometry) | `INVESTIGATION_SKIPPED` (evidence, not a benefit) |
| Clinical findings (`CLINICAL_FINDING`) | checked for exclusions/waiting periods, else `SUPPORTING_ONLY` |
| Evidence strength | `CORROBORATED` (2+ documents), `SINGLE_SOURCE`, `NO_SOURCE_DOCUMENT`, `NO_EVIDENCE` |

**Negation, conditions and exceptions.** Coverage worded with *not, no, never, cannot, neither/nor, except, unless, without, denied, ineligible, non-payable* (also "isn't" and the curly-apostrophe form) is never `SUPPORTED`; it goes to review. Conditional coverage ("provided that", "only if/when/after") also goes to review. An exclusion is a `CONFLICT` only when plain; a double negative ("not excluded"), an exception in its wording or attributes, or a separate related `EXCEPTION` clause makes it `NEEDS_REVIEW`.

**Match quality.** Each clause match is graded `strong`, `weak` or `general`, and the grade is in the output (`clauses[].match`), with the words it matched on (`clauses[].matched_on`). Words are only compared inside one sentence. Everyday wording is rewritten to the clinical term first ("heart attack" = "myocardial infarction", "piles" = "hemorrhoids", ...; the list is `SYNONYMS` in `text_utils.py`). A match that rests only on a vague word ("fever", "cancer", "fracture", "failure", ...; `AMBIGUOUS_WORDS`) is weak, so "Dengue fever" does not match "Fever of unknown origin". Keyword matching is still not medical understanding, so `matched_on` shows the reviewer why a clause matched. A match is *weak* when the clause shares fewer than a third of the finding's key words, or names a different variant ("hiatus hernia" for an "inguinal hernia"). Weak matches are never used as proof.

**Waiting periods** are read as digits or words (`24`, `thirty-six (36)`, `twenty four`, `1.5 years`) and the end date is exact: days and weeks are added as days, months and years as calendar months.

**Mismatches** (inside the evidence): discharge before admission, a dated procedure outside the stay, a date that is not `YYYY-MM-DD`, and a quote that is not in the masked text of its document. Quotes must match **in order** (at least 80% of the words in sequence, with a run of at least half the quote), so masking or OCR changes pass but scrambled words do not. This is the only quote rule used everywhere in the code and tests. A quote is `exact` (all words together, in order) or `approximate` (the rule above, plus: numbers and words such as "not"/"no" must be unchanged, and quotes under 5 words must be exact). An approximate quote is shown with a warning and **cannot support a decision on its own**; a person must check it.

**Evidence integrity.** A citation is *valid evidence* only if it names a document that is in the case, has a supported file type (`.pdf .png .jpg .jpeg`), has a non-empty quote that mentions the finding and was not found false in the masked text. A document id that differs from the case document, a page beyond the document's page count, duplicate or empty documents and unsupported file types are listed as mismatches. A finding can only be `SUPPORTED` when it has valid evidence (`SINGLE_SOURCE` or `CORROBORATED`); otherwise it becomes `NEEDS_REVIEW`. Citation details are checked too: a citation without a document id is a mismatch when the case's citations carry ids; a page that cannot be checked (page count unknown, or no page number) or an id the case cannot confirm is listed under `warnings`, which never block a decision but tell a person what could not be verified. Stay-length conditions such as "24 hours" are not evaluated.

**Required documents.** A required document counts when its file name fits and its text (if the PII shield gave any) agrees, or when its text shows the right kind of document under any file name. A matching name is not enough when the text says otherwise.

**Policy API (live mode).** Every response is checked: a list of clauses, a whole-number `pages` between 1 and 500, no empty or repeated pages, no clause on two pages, and `count` (when given) equal to the clauses received.

**Missing evidence**: no case id, diagnosis, admission date, discharge date or source text; policy start date; pre-authorization reference; pre-existing history; documents the policy requires but the case lacks (a lab, USG or biometry file counts as an investigation report); and every missing document or non-`MATCHED` status reported by Sprint 2.

Overall status, in priority order: `NO_APPROVED_POLICY_CLAUSES`, `INSUFFICIENT_PATIENT_EVIDENCE`, `CONFLICT_FOUND`, `NEEDS_REVIEW` (review findings, unmatched findings or mismatches), `EVIDENCE_INCOMPLETE`, `SUPPORTS_COVERAGE`. Only `APPROVED` clauses are used.

## Output format

`--format facts` writes the case in the same `clinical_facts` format it came in, and adds the decision next to the data it belongs to. One case prints one object, a folder prints a list.

```
case_number, hospital, documents      unchanged from the input
clinical_facts[]                      unchanged (fact_id, category, name, event_date, source_text, citations) plus:
  policy_match                          status, evidence_strength, basis, reasons, clauses[] (clause_id, category, page, match, matched_on)
  citations[]                           every original field plus verified, quote_match, issues[], warnings[]
policy_verification                   overall_status, package, mismatches, missing_evidence, warnings, approved_clauses_used, note
```

A Sprint 1 case-summary file (no `clinical_facts`) is turned into the same shape, with generated `fact_id`s (`F-001`, ...). Without `--format facts`, the plain decision report (text, or `--json`) is printed as before.

Ready-made results for the six sample cases are in `sample_output/` (`<case>.output.json` in the clinical_facts format, `<case>.report.txt` as a readable report).

## Layout

```
policy_matching/text_utils.py   keyword, duration and date helpers
policy_matching/adapters.py     Sprint 1 / clinical_facts / Sprint 2 / PII shield inputs -> common shape, input validation
policy_matching/matching.py     how well a clause is about a finding (strong / weak)
policy_matching/rules.py        per-finding rules and policy document checks
policy_matching/evidence.py     evidence strength, quote verification, mismatches, patient gaps
policy_matching/engine.py       match_case(patient, clauses, masked_index, package)
policy_matching/report.py       readable text report
run_match.py                    command-line runner (offline or live API)
sample_data/                    synthetic Sprint 1 cases, Sprint 2 package output, trimmed masked text, synthetic clauses and context
tests/                          self-contained tests: rules, evidence, matching quality, dates, error handling, integration
.github/workflows/ci.yml        CI on push and pull request to main: pyflakes, pycodestyle, black, pytest (Python 3.10 and 3.12)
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
- Matching is still keyword based. The strong/weak grading and the negation guard reduce false positives but cannot remove them; a clause about a different condition that uses exactly the same words will still match. Synonyms and spelling variants ("appendicectomy" vs "appendectomy") are missed. Both cases end with a person, never a silent pass.
- Negation is detected from the words not/no/never/cannot/nor/neither/exclude/except/unless/without and Team 1's `negations`. It is deliberately cautious: such a coverage clause goes to review instead of being read.
- Document names are matched by file-name words only; the content of a document is not read.
- Input is validated: malformed JSON raises `InvalidInputError` (the runner prints it as one line). Fields that are missing or `null` are treated as empty and reported as missing evidence.
- Age, sum insured, sub-limits, co-payment, room-rent limits and package-specific policy rules are not evaluated.
- Thresholds and rules are not validated against labelled claims, so no accuracy figure can be claimed.
