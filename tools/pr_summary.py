"""Render a cumulative pull-request summary from base vs. head blocklists.

Compares the base branch ``CHF-Ad-Block.txt`` against the PR branch's
``CHF-Ad-Block.txt`` so the PR description always reflects every net
domain added or removed across all commits in the PR, followed by the
latest workflow run's processing report.

Usage (usually driven by GitHub Actions)::

    python tools/pr_summary.py --base base.txt --head CHF-Ad-Block.txt \\
        --latest-report report.md --output pr-body.md

Exits 0 on success, 2 on I/O errors.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable=wrong-import-position
from validate_blocklist import RULE_RE  # noqa: E402

MAX_DISPLAY_DOMAINS = 100


def extract_rule_domains(lines: list[str]) -> set[str]:
    """Return the set of domains defined by ``||domain^`` rules in *lines*."""
    domains: set[str] = set()
    for line in lines:
        match = RULE_RE.match(line.strip())
        if match:
            domains.add(match.group(1))
    return domains


def diff_blocklist_domains(
    base_lines: list[str], head_lines: list[str]
) -> tuple[list[str], list[str]]:
    """Return ``(net_added, net_removed)`` sorted alphabetically."""
    base_domains = extract_rule_domains(base_lines)
    head_domains = extract_rule_domains(head_lines)
    return sorted(head_domains - base_domains), sorted(base_domains - head_domains)


def _append_domain_section(lines: list[str], title: str, domains: list[str]) -> None:
    """Append a capped bullet list of *domains* to *lines* when non-empty."""
    if not domains:
        return
    lines.append(f"**{title} ({len(domains)}):**")
    for domain in domains[:MAX_DISPLAY_DOMAINS]:
        safe = domain.replace("`", "'")[:200]
        lines.append(f"- `{safe}`")
    if len(domains) > MAX_DISPLAY_DOMAINS:
        lines.append(f"- ... and {len(domains) - MAX_DISPLAY_DOMAINS} more")
    lines.append("")


def format_pr_body(net_added: list[str], net_removed: list[str], latest_report: str = "") -> str:
    """Render the PR body showing cumulative PR diffs and the latest run."""
    lines = ["### CHF-Ad-Block: pull request summary", ""]
    if not net_added and not net_removed:
        lines.extend(["No net domain changes relative to the base branch.", ""])
    else:
        _append_domain_section(lines, "Net added in this PR", net_added)
        _append_domain_section(lines, "Net removed in this PR", net_removed)
    report = latest_report.strip()
    if report:
        lines.extend(["---", "", "**Latest run:**", "", report, ""])
    return "\n".join(lines).rstrip() + "\n"


def _read_text(path: Path) -> str | None:
    """Read UTF-8 text from *path*, or None (error printed) on failure."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 on success, 2 on I/O errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="base branch blocklist file")
    parser.add_argument("--head", type=Path, required=True, help="PR branch blocklist file")
    parser.add_argument(
        "--latest-report", type=Path, default=None, help="latest batch report.md to include"
    )
    parser.add_argument("--output", type=Path, required=True, help="write PR body markdown here")
    args = parser.parse_args(argv)

    base_text = _read_text(args.base)
    head_text = _read_text(args.head)
    if base_text is None or head_text is None:
        return 2

    latest_report = ""
    if args.latest_report is not None:
        loaded = _read_text(args.latest_report)
        if loaded is None:
            return 2
        latest_report = loaded

    net_added, net_removed = diff_blocklist_domains(base_text.splitlines(), head_text.splitlines())
    body = format_pr_body(net_added, net_removed, latest_report)
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(body, encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"error: cannot write {args.output}: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
