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
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable=wrong-import-position
from add_domain import add_no_check_alive_argument, insert_domains, normalize_candidates, resolves  # noqa: E402
from validate_blocklist import read_lines, write_blocklist_lines, write_report  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
SECTION_HEADINGS = ("domains to add", "blocked domain")
_EXACT_HEADINGS = frozenset({"domains to add", "blocked domain(s)", "blocked domains"})


def _is_section_heading(line: str) -> bool:
    """Return True for a form heading line (``### Domains to add`` etc.).

    Only headings that *start* with a known phrase count: exact form
    headings, or the same phrase followed by a parenthetical note or a
    colon. A comment merely mentioning the phrase does not switch the
    extractor into section mode.
    """
    heading = line.lstrip("#").strip().lower()
    if heading in _EXACT_HEADINGS:
        return True
    return any(
        heading.startswith(phrase + suffix) for phrase in SECTION_HEADINGS for suffix in (" (", ":")
    )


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
            if _is_section_heading(line):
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
    normalized, invalid = normalize_candidates(raw_candidates)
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


def render_domain_sections(
    sections: tuple[tuple[str, list[str]], ...], *, cap: int = 50
) -> list[str]:
    """Render capped bullet sections as Markdown lines (shared by the inbox tools)."""
    lines: list[str] = []
    for title, values in sections:
        if not values:
            continue
        lines.append(f"**{title} ({len(values)}):**")
        for value in values[:cap]:
            safe = value.replace("`", "'")[:200]
            lines.append(f"- `{safe}`")
        if len(values) > cap:
            lines.append(f"- ... and {len(values) - cap} more")
        lines.append("")
    return lines


def format_outcome_report(
    title: str, sections: tuple[tuple[str, list[str]], ...], *, cap: int = 50
) -> str:
    """Render a titled outcome report from *sections* of candidate values."""
    lines = [title, ""]
    if not any(values for _section_title, values in sections):
        lines.append("No domain candidates were found in the submission.")
        return "\n".join(lines) + "\n"
    lines.extend(render_domain_sections(sections, cap=cap))
    return "\n".join(lines) + "\n"


def format_report_md(report: dict[str, list[str]]) -> str:
    """Render a processing *report* as a short GitHub-flavored summary."""
    return format_outcome_report(
        "### CHF-Ad-Block: domain processing result",
        (
            ("Added", report["added"]),
            ("Rejected (already in main list)", report["already_present"]),
            ("Does not resolve, skipped", report["dead"]),
            ("Invalid, skipped", report["invalid"]),
        ),
    )


def add_inbox_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the arguments shared by both inbox tools to *parser*."""
    parser.add_argument("--input", type=Path, required=True, help="inbox text file to process")
    parser.add_argument("--blocklist", type=Path, default=DEFAULT_BLOCKLIST, help="blocklist file")
    parser.add_argument("--report", type=Path, default=None, help="write JSON report here")
    parser.add_argument("--report-md", type=Path, default=None, help="write Markdown summary here")


def load_inbox(args: argparse.Namespace) -> tuple[list[str], list[str]] | None:
    """Load inbox text lines and blocklist lines for *args*; None on I/O error."""
    input_lines = read_lines(args.input)
    if input_lines is None:
        return None
    lines = read_lines(args.blocklist)
    if lines is None:
        return None
    return input_lines, lines


def load_candidates(args: argparse.Namespace) -> tuple[list[str], list[str]] | None:
    """Load inbox candidates and blocklist lines for *args*; None on I/O error."""
    loaded = load_inbox(args)
    if loaded is None:
        return None
    input_lines, lines = loaded
    return extract_candidates("\n".join(input_lines)), lines


def parse_and_load_inbox(
    parser: argparse.ArgumentParser, argv: list[str] | None
) -> tuple[argparse.Namespace, tuple[list[str], list[str]] | None]:
    """Parse *argv* with *parser* and load candidates via ``load_candidates``."""
    args = parser.parse_args(argv)
    return args, load_candidates(args)


def finish_inbox_run(
    args: argparse.Namespace,
    new_lines: list[str],
    report: dict[str, list[str]],
    changed_key: str,
    format_report: Callable[[dict[str, list[str]]], str],
) -> int:
    """Print the report, write report files, then apply blocklist changes.

    Reports go first, so a report failure leaves the blocklist untouched.
    The blocklist is written only when *changed_key* is non-empty.
    """
    print(format_report(report), end="")
    if args.report is not None and not write_report(
        args.report, json.dumps(report, indent=2) + "\n"
    ):
        return 2
    if args.report_md is not None and not write_report(args.report_md, format_report(report)):
        return 2
    if report[changed_key]:
        if not write_blocklist_lines(args.blocklist, new_lines):
            return 2
        print(f"Updated {args.blocklist}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 when processed, 2 on I/O errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    add_inbox_arguments(parser)
    add_no_check_alive_argument(parser)
    args, loaded = parse_and_load_inbox(parser, argv)
    if loaded is None:
        return 2
    candidates, lines = loaded
    new_lines, report = process_candidates(lines, candidates, not args.no_check_alive)
    return finish_inbox_run(args, new_lines, report, "added", format_report_md)


if __name__ == "__main__":
    raise SystemExit(main())
