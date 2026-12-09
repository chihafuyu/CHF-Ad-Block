"""Add domains to CHF-Ad-Block.txt without editing the file by hand.

Accepts bare domains, pasted ``||domain^`` rules, or full URLs. Input is
normalized (scheme/path/port stripped, lowercased), validated, checked to
resolve in DNS (dead domains are not added; see ``--no-check-alive``),
de-duplicated against the whole blocklist, and inserted at its alphabetical
position in the single sorted rule list. Invalid input aborts before
anything is written.

Usage::

    python tools/add_domain.py example.com
    python tools/add_domain.py ads.example.net https://www.example.org/banner.js
    python tools/add_domain.py --file more_domains.txt
    python tools/add_domain.py --dry-run example.com

Afterwards, verify the result with ``python tools/validate_blocklist.py``.
"""

from __future__ import annotations

import argparse
import re
import socket
import sys
from bisect import bisect_left
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable-next=wrong-import-position
from validate_blocklist import (
    RULE_RE,
    is_valid_domain,
    read_lines,
    refresh_header,
    write_blocklist_lines,
)  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"


def normalize_domain(raw: str) -> str:
    """Normalize pasted input (URL/rule/domain) to a bare lowercase domain.

    Raises ``ValueError`` for anything that is not a plain domain: IP
    literals, wildcards, spaces. A pasted ``||...^`` rule must already be a
    pure domain rule — path rules are rejected rather than silently widened
    to the whole domain. A leading ``www.`` is kept exactly as given,
    because ``||www.example.com^`` does not cover the bare ``example.com``.
    """
    value = raw.strip()
    if value.startswith("||"):
        value = value[2:]
    if value.endswith("^"):
        value = value[:-1]
    if "://" in value:
        value = value.split("://", 1)[1]
        value = value.split("@")[-1]
        value = re.split(r"[/?#]", value, maxsplit=1)[0]
    value = value.split(":", 1)[0]
    value = value.rstrip(".").lower()
    if not is_valid_domain(value):
        raise ValueError(f"invalid domain: {raw!r}")
    return value


def normalize_candidates(raw_candidates: list[str]) -> tuple[list[str], list[str]]:
    """Normalize inbox candidates, collecting de-duplicated invalid raw values.

    The inbox tools report outcomes per candidate, so invalid inputs are
    returned verbatim (de-duplicated, order preserved) instead of errors.
    """
    normalized: list[str] = []
    invalid: list[str] = []
    for raw in raw_candidates:
        try:
            normalized.append(normalize_domain(raw))
        except ValueError:
            invalid.append(raw)
    return normalized, list(dict.fromkeys(invalid))


def resolves(domain: str) -> bool:
    """Return True when *domain* resolves in DNS from this machine."""
    try:
        infos = socket.getaddrinfo(domain, None)
    except OSError, UnicodeError:
        return False
    return bool(infos)


def _filter_resolving(domains: list[str]) -> tuple[list[str], list[str]]:
    """Split de-duplicated *domains* into (resolving, not resolving)."""
    alive: list[str] = []
    dead: list[str] = []
    for domain in dict.fromkeys(domains):
        (alive if resolves(domain) else dead).append(domain)
    return alive, dead


def _apply_alive_gate(skip_check: bool, domains: list[str]) -> list[str]:
    """Return only resolving domains, reporting the dead ones; or all if skipped."""
    if skip_check:
        return domains
    alive, dead = _filter_resolving(domains)
    for domain in dead:
        print(f"does not resolve, not added: ||{domain}^")
    return alive


def _insertion_positions(lines: list[str], added_sorted: list[str]) -> dict[int, list[str]]:
    """Map line indexes to new rule lines to emit before that index.

    Positions come from bisecting the existing rule domains, so building
    the plan is O((lines + added) log lines) instead of rescanning the
    whole file for every inserted domain. A domain larger than every
    existing rule goes right after the last rule line; with no rules at
    all, new rules go at the end of the file.
    """
    rule_indexes: list[int] = []
    rule_domains: list[str] = []
    for index, line in enumerate(lines):
        match = RULE_RE.match(line.strip())
        if match:
            rule_indexes.append(index)
            rule_domains.append(match.group(1))
    positions: dict[int, list[str]] = {}
    for domain in added_sorted:
        pos = bisect_left(rule_domains, domain)
        if pos < len(rule_indexes):
            insert_at = rule_indexes[pos]
        elif rule_indexes:
            insert_at = rule_indexes[-1] + 1
        else:
            insert_at = len(lines)
        positions.setdefault(insert_at, []).append(f"||{domain}^")
    return positions


def insert_domains(
    lines: list[str], domains: list[str], now: datetime | None = None
) -> tuple[list[str], list[str], list[str]]:
    """Insert new ``||domain^`` rules at their alphabetical positions.

    Also refreshes the header (entries count and timestamps) when any
    domain was added. Returns ``(new_lines, added, skipped_duplicates)``.
    """
    existing: set[str] = set()
    for line in lines:
        match = RULE_RE.match(line.strip())
        if match:
            existing.add(match.group(1))
    added: list[str] = []
    skipped: list[str] = []
    for domain in dict.fromkeys(domains):
        if domain in existing:
            skipped.append(domain)
        else:
            existing.add(domain)
            added.append(domain)
    positions = _insertion_positions(lines, sorted(added))
    new_lines: list[str] = []
    for index, line in enumerate(lines):
        new_lines.extend(positions.get(index, ()))
        new_lines.append(line)
    new_lines.extend(positions.get(len(lines), ()))
    if added:
        refresh_header(new_lines, now)
    return new_lines, added, skipped


def _collect_inputs(args: argparse.Namespace) -> list[str] | None:
    """Gather raw inputs from positional domains plus ``--file``; None on I/O error.

    File entries are read through the shared ``read_lines`` helper, so a
    missing or non-UTF-8 file is a clean error here instead of a traceback.
    Blank lines and ``#``/``!`` lines in the file are ignored.
    """
    raw_inputs = list(args.domains)
    if args.file is None:
        return raw_inputs
    file_lines = read_lines(args.file)
    if file_lines is None:
        return None
    for line in file_lines:
        entry = line.strip()
        if entry and not entry.startswith(("#", "!")):
            raw_inputs.append(entry)
    return raw_inputs


def _normalize_inputs(raw_inputs: list[str]) -> tuple[list[str], list[str]]:
    """Normalize every input, collecting (normalized, errors)."""
    normalized: list[str] = []
    errors: list[str] = []
    for raw in raw_inputs:
        try:
            normalized.append(normalize_domain(raw))
        except ValueError as exc:
            errors.append(str(exc))
    return normalized, errors


def _prepare_inputs(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> tuple[list[str] | None, int]:
    """Collect, normalize, and DNS-gate CLI inputs.

    Returns ``(domains, 0)`` on success or ``(None, exit_code)`` after
    printing the problem (1 invalid input, 2 unreadable --file).
    """
    raw_inputs = _collect_inputs(args)
    if raw_inputs is None:
        return None, 2
    if not raw_inputs:
        parser.error("give at least one domain or a --file with domains")
    normalized, errors = _normalize_inputs(raw_inputs)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return None, 1
    return _apply_alive_gate(args.no_check_alive, normalized), 0


def add_no_check_alive_argument(parser: argparse.ArgumentParser) -> None:
    """Add the shared ``--no-check-alive`` flag to *parser*."""
    parser.add_argument(
        "--no-check-alive",
        action="store_true",
        help="skip the DNS existence check (offline use)",
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 on success, 1 on bad input, 2 on I/O errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domains", nargs="*", help="domain, ||domain^ rule, or URL to add")
    parser.add_argument("--file", type=Path, help="file with one domain per line")
    parser.add_argument("--blocklist", type=Path, default=DEFAULT_BLOCKLIST, help="blocklist file")
    parser.add_argument("--dry-run", action="store_true", help="show what would be added")
    add_no_check_alive_argument(parser)
    args = parser.parse_args(argv)

    normalized, exit_code = _prepare_inputs(parser, args)
    if normalized is None:
        return exit_code
    if not normalized:
        print("Nothing to add.")
        return 0

    lines = read_lines(args.blocklist)
    if lines is None:
        return 2
    new_lines, added, skipped = insert_domains(lines, normalized)

    for domain in skipped:
        print(f"rejected (already in main list): ||{domain}^")
    if not added:
        print("Nothing to add.")
        return 0
    if args.dry_run:
        print("Would add:")
    else:
        if not write_blocklist_lines(args.blocklist, new_lines):
            return 2
        print(f"Added {len(added)} domain(s) to {args.blocklist}:")
    for domain in added:
        print(f"  ||{domain}^")
    if not args.dry_run:
        print("Verify with: python tools/validate_blocklist.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
