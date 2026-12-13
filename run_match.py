"""Match patient evidence with approved policy clauses.

Offline, with a clauses file (one case file, or a folder of case files):
    python run_match.py sample_data/sprint1_cases --clauses sample_data/policy_clauses.json \\
        --context sample_data/case_context.json --masked sample_data/masked_text.json \\
        --package sample_data/sprint2_package_matching_output.json

Live, reading approved clauses from the policy API (needs RFI_API_KEY):
    python run_match.py sample_data/sprint1_cases/SP-02-001.json --api http://127.0.0.1:8000 \\
        --insurer "ICICI Lombard General Insurance Company Limited" --product Elevate
"""

import argparse
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

from policy_matching import (
    export_clinical_facts,
    InvalidInputError,
    format_report,
    masked_text_index,
    match_case,
    normalize_case,
    package_for_case,
)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as error:  # missing file, or invalid JSON
        raise SystemExit(f"Could not read {path}: {error}") from error


def case_files(path):
    path = Path(path)
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    if not files:
        raise SystemExit(f"No case JSON files found in {path}")
    return files


MAX_PAGES = 500  # stop a wrong "pages" value from looping for ever


def check_clause_page(data, page, seen_ids, where):
    """Validate one API page; return its clauses and the number of pages it reports."""
    if not isinstance(data, dict):
        raise SystemExit(f"{where}: the response is not a JSON object.")
    results, pages = data.get("results"), data.get("pages", 1)
    if not isinstance(results, list) or not all(isinstance(item, dict) for item in results):
        raise SystemExit(f"{where}: 'results' must be a list of clauses.")
    if isinstance(pages, bool) or not isinstance(pages, int) or not 1 <= pages <= MAX_PAGES:
        raise SystemExit(f"{where}: 'pages' must be a whole number from 1 to {MAX_PAGES}, got {pages!r}.")
    if page > pages:
        raise SystemExit(f"{where}: asked for page {page} but the API reports only {pages} pages.")
    if not results and page < pages:
        raise SystemExit(f"{where}: page {page} of {pages} is empty, so the clause list would be incomplete.")
    for item in results:
        clause_id = item.get("clause_id")
        if clause_id is not None and clause_id in seen_ids:
            raise SystemExit(f"{where}: clause {clause_id} appears on more than one page.")
        seen_ids.add(clause_id)
    expected = data.get("count")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)):
        raise SystemExit(f"{where}: 'count' must be a whole number.")
    return results, pages, expected


def load_clauses_from_api(base_url, insurer, product, version=None, applicable_date=None):
    """Read every page of approved clauses from the policy API, checking each response."""
    params = {"insurer": insurer, "product": product, "page_size": 100}
    if version:
        params["version"] = version
    if applicable_date:
        params["applicable_date"] = applicable_date
    clauses, seen_ids, page, pages, expected = [], set(), 1, 1, None
    while page <= pages:
        params["page"] = page
        url = f"{base_url}/api/policy/v1/integrations/team2/clauses/?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"X-API-Key": os.environ.get("RFI_API_KEY", "")})
        where = f"Policy API page {page}"
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.load(response)
        except (OSError, ValueError) as error:  # HTTPError/URLError are OSError; ValueError is bad JSON
            raise SystemExit(f"Could not read clauses from {base_url}: {error}") from error
        results, pages, expected = check_clause_page(data, page, seen_ids, where)
        clauses += results
        page += 1
    if expected is not None and expected != len(clauses):
        raise SystemExit(f"Policy API reported {expected} clauses but {len(clauses)} were received.")
    return clauses


def run_cases(args):
    """[(original case JSON, match result)] for every case file."""
    contexts = read_json(args.context) if args.context else {}
    if not isinstance(contexts, dict):
        raise InvalidInputError("the context file must be a JSON object keyed by case id.")
    masked = masked_text_index(read_json(args.masked)) if args.masked else {}
    packages = read_json(args.package) if args.package else []
    offline_clauses = read_json(args.clauses) if args.clauses else None
    if args.clauses and not isinstance(offline_clauses, list):
        raise InvalidInputError("the clauses file must be a JSON list of clauses.")

    pairs = []
    for file in case_files(args.patient):
        raw = read_json(file)
        try:
            patient = normalize_case(raw)
        except InvalidInputError as error:
            raise InvalidInputError(f"{file}: {error}") from error
        extra_context = contexts.get(patient["case_id"]) or {}
        if not isinstance(extra_context, dict):
            raise InvalidInputError(f"context for {patient['case_id']} must be a JSON object.")
        patient["case_context"] = {**extra_context, **patient["case_context"]}
        if offline_clauses is not None:
            clauses = offline_clauses
        else:
            clauses = load_clauses_from_api(
                args.api, args.insurer, args.product, args.version, patient["admission_date"]
            )
        result = match_case(patient, clauses, masked, package_for_case(packages, patient["case_id"]))
        pairs.append((raw, result))
    return pairs


def run(args):
    return [result for _, result in run_cases(args)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("patient", help="case JSON file, or a folder of case JSON files")
    parser.add_argument("--clauses", help="clauses JSON file (offline mode)")
    parser.add_argument("--api", help="base URL of the Django backend (live mode)")
    parser.add_argument("--insurer")
    parser.add_argument("--product")
    parser.add_argument("--version")
    parser.add_argument("--context", help="JSON {case id: {policy_start_date, ...}}")
    parser.add_argument("--masked", help="masked_output.json from the PII shield")
    parser.add_argument("--package", help="Sprint 2 package-matching output JSON")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.add_argument(
        "--format",
        choices=("result", "facts"),
        default="result",
        help="result: the decision report (default); facts: your clinical_facts case plus the decision",
    )
    args = parser.parse_args()

    if not args.clauses and not (args.api and args.insurer and args.product):
        parser.error("give --clauses, or --api with --insurer and --product")

    try:
        pairs = run_cases(args)
    except InvalidInputError as error:
        raise SystemExit(f"Invalid input: {error}") from error
    if args.format == "facts":
        documents = [export_clinical_facts(raw, result) for raw, result in pairs]
        print(json.dumps(documents[0] if len(documents) == 1 else documents, indent=2))
    elif args.json:
        print(json.dumps([result for _, result in pairs], indent=2))
    else:
        print("\n\n".join(format_report(result) for _, result in pairs))


if __name__ == "__main__":
    main()
