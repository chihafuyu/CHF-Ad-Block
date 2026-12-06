"""Remove reported false-positive domains from CHF-Ad-Block.txt.

Reads inbox text (the false-positive issue form, or a plain file), takes
only candidate lines via add_from_inbox.extract_candidates, normalizes
them, and removes the ones present in the blocklist. Absent and invalid
candidates are reported, never treated as errors. A JSON/Markdown report
describes the outcome of every candidate. Used by
.github/workflows/remove-false-positives.yml, which turns the result
into a pull request for maintainer review — nothing here touches the
main branch directly.

Usage (usually driven by GitHub Actions)::

    python tools/remove_domains.py --input queue.txt --report report.json

Exits 0 when the batch was processed, 2 on I/O errors.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable=wrong-import-position,duplicate-code
from add_domain import normalize_domain  # noqa: E402
from add_from_inbox import extract_candidates  # noqa: E402
from validate_blocklist import refresh_header  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"
RULE_RE = re.compile(r"^\|\|([a-z0-9._\-]+)\^$")


def process_removal(
    lines: list[str], raw_candidates: list[str], now: datetime | None = None
) -> tuple[list[str], dict[str, list[str]]]:
    """Remove normalized candidates present in *lines*.

    Returns ``(new_lines, report)`` where report maps each outcome
    (removed / not_present / invalid) to its domains. The header is
    refreshed only when something was actually removed.
    """
    normalized: list[str] = []
    invalid: list[str] = []
    for raw in raw_candidates:
        try:
            normalized.append(normalize_domain(raw))
        except ValueError:
            invalid.append(raw)
    present: set[str] = set()
    for line in lines:
        match = RULE_RE.match(line.strip())
        if match:
            present.add(match.group(1))
    removed: list[str] = []
    not_present: list[str] = []
    for domain in dict.fromkeys(normalized):
        (removed if domain in present else not_present).append(domain)
    if not removed:
        return list(lines), {"removed": [], "not_present": not_present, "invalid": invalid}
    removed_set = set(removed)
    new_lines = [
        line
        for line in lines
        if not (match := RULE_RE.match(line.strip())) or match.group(1) not in removed_set
    ]
    refresh_header(new_lines, now)
    return new_lines, {"removed": removed, "not_present": not_present, "invalid": invalid}


def format_report_md(report: dict[str, list[str]]) -> str:
    """Render a removal *report* as a short GitHub-flavored summary."""
    sections = (
        ("Removed", report["removed"]),
        ("Not in this list, skipped", report["not_present"]),
        ("Invalid, skipped", report["invalid"]),
    )
    lines = ["### CHF-Ad-Block: false-positive processing result", ""]
    if not any(values for _title, values in sections):
        lines.append("No domain candidates were found in the submission.")
        return "\n".join(lines) + "\n"
    for title, values in sections:
        if not values:
            continue
        lines.append(f"**{title} ({len(values)}):**")
        for value in values[:50]:
            safe = value.replace("`", "'")[:200]
            lines.append(f"- `{safe}`")
        if len(values) > 50:
            lines.append(f"- ... and {len(values) - 50} more")
        lines.append("")
    return "\n".join(lines)


def _read_lines(path: Path) -> list[str] | None:
    """Read file lines, or None (error already printed) on failure."""
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None


def _write_report(path: Path, text: str) -> bool:
    """Write *text* to *path* (creating parents); False on I/O error."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"error: cannot write {path}: {exc}", file=sys.stderr)
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 when processed, 2 on I/O errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="inbox text file to process")
    parser.add_argument("--blocklist", type=Path, default=DEFAULT_BLOCKLIST, help="blocklist file")
    parser.add_argument("--report", type=Path, default=None, help="write JSON report here")
    parser.add_argument("--report-md", type=Path, default=None, help="write Markdown summary here")
    args = parser.parse_args(argv)

    input_lines = _read_lines(args.input)
    if input_lines is None:
        return 2
    lines = _read_lines(args.blocklist)
    if lines is None:
        return 2

    candidates = extract_candidates("\n".join(input_lines))
    new_lines, report = process_removal(lines, candidates)
    print(format_report_md(report), end="")
    if report["removed"]:
        try:
            args.blocklist.write_text("\n".join(new_lines) + "\n", encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"error: cannot write {args.blocklist}: {exc}", file=sys.stderr)
            return 2
        print(f"Updated {args.blocklist}")
    if args.report is not None and not _write_report(
        args.report, json.dumps(report, indent=2) + "\n"
    ):
        return 2
    if args.report_md is not None and not _write_report(args.report_md, format_report_md(report)):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
