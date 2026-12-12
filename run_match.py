"""Match patient evidence with approved policy clauses.

Offline, with a clauses file (one case file, or a folder of case files):
    python run_match.py sample_data/sprint1_cases --clauses sample_data/policy_clauses.json \\
        --context sample_data/case_context.json --masked sample_data/masked_text.json \\
        --package ../sprint-2-team2/sprint2_package_matching_output.json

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
    format_report,
    masked_text_index,
    match_case,
    normalize_case,
    package_for_case,
)


def read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def case_files(path):
    path = Path(path)
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    if not files:
        raise SystemExit(f"No case JSON files found in {path}")
    return files


def load_clauses_from_api(base_url, insurer, product, version=None, applicable_date=None):
    """Read every page of approved clauses from the policy API."""
    params = {"insurer": insurer, "product": product, "page_size": 100}
    if version:
        params["version"] = version
    if applicable_date:
        params["applicable_date"] = applicable_date
    clauses, page = [], 1
    while True:
        params["page"] = page
        url = f"{base_url}/api/policy/v1/integrations/team2/clauses/?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"X-API-Key": os.environ.get("RFI_API_KEY", "")})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.load(response)
        except OSError as error:  # HTTPError and URLError are both OSError
            raise SystemExit(f"Could not read clauses from {base_url}: {error}") from error
        clauses += data.get("results", [])
        if page >= data.get("pages", 1):
            return clauses
        page += 1


def run(args):
    contexts = read_json(args.context) if args.context else {}
    masked = masked_text_index(read_json(args.masked)) if args.masked else {}
    packages = read_json(args.package) if args.package else []
    offline_clauses = read_json(args.clauses) if args.clauses else None

    results = []
    for file in case_files(args.patient):
        patient = normalize_case(read_json(file))
        patient["case_context"] = {**contexts.get(patient["case_id"], {}), **patient["case_context"]}
        if offline_clauses is not None:
            clauses = offline_clauses
        else:
            clauses = load_clauses_from_api(
                args.api, args.insurer, args.product, args.version, patient["admission_date"]
            )
        results.append(match_case(patient, clauses, masked, package_for_case(packages, patient["case_id"])))
    return results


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
    args = parser.parse_args()

    if not args.clauses and not (args.api and args.insurer and args.product):
        parser.error("give --clauses, or --api with --insurer and --product")

    results = run(args)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print("\n\n".join(format_report(result) for result in results))


if __name__ == "__main__":
    main()
