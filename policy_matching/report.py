"""Turn a match result into readable text."""

ICONS = {
    "SUPPORTED": "[OK]       ",
    "CONFLICT": "[CONFLICT] ",
    "NEEDS_REVIEW": "[REVIEW]   ",
    "NO_POLICY_MATCH": "[NO MATCH] ",
    "SUPPORTING_ONLY": "[SUPPORT]  ",
    "INVESTIGATION_SKIPPED": "[SKIPPED]  ",
}
INDENT = " " * 13


def _where(entry):
    page = f" p.{entry['page_number']}" if entry.get("page_number") else ""
    return f"{entry.get('file_name') or 'unknown document'}{page}"


def format_report(result):
    lines = [f"Case {result['case_id']}: {result['overall_status']}"]
    package = result.get("package")
    if package:
        lines.append(
            f"Sprint 2 package: {package['package_code']} ({package['status']}), "
            f"documents {package['completeness']}"
        )
    lines.append("")

    for finding in result["findings"]:
        lines.append(
            f"{ICONS.get(finding['status'], '[?]')}{finding['type']}: {finding['name']} "
            f"[{finding['evidence_strength']}]"
        )
        for reason in finding["reasons"]:
            lines.append(f"{INDENT}- {reason}")
        for clause in finding["clauses"]:
            matched = ", ".join(clause.get("matched_on") or [])
            how = f"{clause.get('match')}: {matched}" if matched else clause.get("match")
            lines.append(
                f"{INDENT}policy p.{clause['page_start']} ({clause['category']}, {how}): "
                f"{clause['text'][:80]}"
            )
        for entry in finding["evidence"]:
            mark = {True: "verified", False: "NOT FOUND", None: "unchecked"}[entry.get("verified")]
            lines.append(f"{INDENT}evidence {_where(entry)} ({mark})")

    if result["mismatches"]:
        lines += ["", "Mismatches:"]
        lines += [f"  - {m['item']}: {m['detail']}" for m in result["mismatches"]]
    if result.get("warnings"):
        lines += ["", "Cannot be fully checked (a person should look):"]
        seen = set()
        for warning in result["warnings"]:
            line = f"  - {warning['item']}: {warning['detail']}"
            if line not in seen:
                seen.add(line)
                lines.append(line)
    if result["missing_evidence"]:
        lines += ["", "Missing evidence:"]
        lines += [f"  - {m['item']}: {m['why']} ({m['source']})" for m in result["missing_evidence"]]
    lines += [
        "",
        f"Approved clauses used: {result['approved_clauses_used']} "
        f"(unapproved ignored: {result['unapproved_clauses_ignored']})",
        result["note"],
    ]
    return "\n".join(lines)
