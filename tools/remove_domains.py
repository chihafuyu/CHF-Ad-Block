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
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable=wrong-import-position
from add_domain import normalize_candidates  # noqa: E402
from add_from_inbox import (
    add_inbox_arguments,
    finish_inbox_run,
    format_outcome_report,
    parse_and_load_inbox,
)  # noqa: E402
from validate_blocklist import RULE_RE, refresh_header  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"


def process_removal(
    lines: list[str], raw_candidates: list[str], now: datetime | None = None
) -> tuple[list[str], dict[str, list[str]]]:
    """Remove normalized candidates present in *lines*.

    Returns ``(new_lines, report)`` where report maps each outcome
    (removed / not_present / invalid) to its domains. The header is
    refreshed only when something was actually removed.
    """
    normalized, invalid = normalize_candidates(raw_candidates)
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
    new_lines: list[str] = []
    for line in lines:
        match = RULE_RE.match(line.strip())
        if match and match.group(1) in removed_set:
            continue
        new_lines.append(line)
    refresh_header(new_lines, now)
    return new_lines, {"removed": removed, "not_present": not_present, "invalid": invalid}


def format_report_md(report: dict[str, list[str]]) -> str:
    """Render a removal *report* as a short GitHub-flavored summary."""
    return format_outcome_report(
        "### CHF-Ad-Block: false-positive processing result",
        (
            ("Removed", report["removed"]),
            ("Not in this list, skipped", report["not_present"]),
            ("Invalid, skipped", report["invalid"]),
        ),
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 when processed, 2 on I/O errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    add_inbox_arguments(parser)
    args, loaded = parse_and_load_inbox(parser, argv)
    if loaded is None:
        return 2
    candidates, lines = loaded
    new_lines, report = process_removal(lines, candidates)
    return finish_inbox_run(args, new_lines, report, "removed", format_report_md)


if __name__ == "__main__":
    raise SystemExit(main())
