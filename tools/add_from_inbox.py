"""Process a batch of candidate domains from an inbox text (phone-friendly).

The input is free text as submitted through the GitHub issue template (or
a plain file): one candidate per line, URLs and ``||domain^`` rules
accepted. When the text contains a ``### Domains to add`` heading (the
issue form), only that section is read. Each candidate is normalized,
invalid ones are reported, non-resolving ones are skipped (unless
``--no-check-alive``), duplicates are skipped, and the survivors are
inserted into CHF-Ad-Block.txt via the same logic as add_domain.py.
A JSON/Markdown report lists exactly what happened to every candidate.

Usage (usually driven by .github/workflows/add-domains.yml)::

    python tools/add_from_inbox.py --input queue.txt
    python tools/add_from_inbox.py --input queue.txt --report report.json

Exits 0 when the batch was processed (even if some candidates were
rejected), 2 on I/O errors.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable=wrong-import-position,duplicate-code
from add_domain import insert_domains, normalize_domain, resolves  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
SECTION_HEADINGS = ("domains to add", "blocked domain")


def _split_candidate_line(line: str) -> list[str]:
    """Split one candidate line into individual candidates.

    Lines are normally one domain each, but the single-line
    ``workflow_dispatch`` form cannot hold line breaks, so bare
    space/comma/semicolon-separated domains on one line are split too.
    Lines containing a URL (``://``) are kept whole, as are their paths.
    A leading markdown bullet (``- ``) is dropped.
    """
    value = line[1:].strip() if line.startswith("- ") else line
    if "://" in value:
        return [value]
    return [token for token in re.split(r"[\s,;]+", value) if token]


def extract_candidates(text: str) -> list[str]:
    """Extract raw candidate lines from inbox *text*.

    HTML comments are stripped. If a ``### Domains to add`` heading (add
    form) or ``### Blocked domain(s)`` heading (false-positive form)
    exists, only lines under it (until the next heading) are candidates;
    otherwise every non-empty, non-comment line is. Each candidate line
    may carry several bare domains separated by spaces or commas (see
    ``_split_candidate_line``).
    """
    cleaned = _HTML_COMMENT_RE.sub("", text)
    candidates: list[str] = []
    in_section = False
    found_section = False
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if line.startswith("#"):
            if any(heading in line.lower() for heading in SECTION_HEADINGS):
                in_section = True
                found_section = True
            elif in_section:
                in_section = False
            continue
        if found_section and not in_section:
            continue
        if line:
            candidates.extend(_split_candidate_line(line))
    return candidates


def process_candidates(
    lines: list[str], raw_candidates: list[str], check_alive: bool = True
) -> tuple[list[str], dict[str, list[str]]]:
    """Normalize, gate, and insert candidates into blocklist *lines*.

    Returns ``(new_lines, report)`` where report maps each outcome
    (added / already_present / dead / invalid) to its domains.
    """
    normalized: list[str] = []
    invalid: list[str] = []
    for raw in raw_candidates:
        try:
            normalized.append(normalize_domain(raw))
        except ValueError:
            invalid.append(raw)
    alive: list[str] = []
    dead: list[str] = []
    for domain in dict.fromkeys(normalized):
        if check_alive and not resolves(domain):
            dead.append(domain)
        else:
            alive.append(domain)
    new_lines, added, skipped = insert_domains(lines, alive)
    report = {
        "added": added,
        "already_present": skipped,
        "dead": dead,
        "invalid": invalid,
    }
    return new_lines, report


def format_report_md(report: dict[str, list[str]]) -> str:
    """Render a processing *report* as a short GitHub-flavored summary."""
    sections = (
        ("Added", report["added"]),
        ("Rejected (already in main list)", report["already_present"]),
        ("Does not resolve, skipped", report["dead"]),
        ("Invalid, skipped", report["invalid"]),
    )
    lines = ["### CHF-Ad-Block: domain processing result", ""]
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
    parser.add_argument(
        "--no-check-alive",
        action="store_true",
        help="skip the DNS existence check (offline use)",
    )
    args = parser.parse_args(argv)

    input_lines = _read_lines(args.input)
    if input_lines is None:
        return 2
    lines = _read_lines(args.blocklist)
    if lines is None:
        return 2

    candidates = extract_candidates("\n".join(input_lines))
    new_lines, report = process_candidates(lines, candidates, not args.no_check_alive)
    print(format_report_md(report), end="")
    if report["added"]:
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
