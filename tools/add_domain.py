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
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable-next=wrong-import-position
from validate_blocklist import is_valid_domain, refresh_header  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"
RULE_RE = re.compile(r"^\|\|([a-z0-9._\-]+)\^$")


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


def _insertion_index(lines: list[str], domain: str) -> int:
    """Index at which ``||domain^`` belongs to keep the rules sorted."""
    insert_at = len(lines)
    for index, line in enumerate(lines):
        match = RULE_RE.match(line.strip())
        if match is None:
            continue
        insert_at = index + 1
        if match.group(1) > domain:
            return index
    return insert_at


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
    new_lines = list(lines)
    for domain in sorted(added, reverse=True):
        new_lines.insert(_insertion_index(new_lines, domain), f"||{domain}^")
    if added:
        refresh_header(new_lines, now)
    return new_lines, added, skipped


def _read_file_inputs(path: Path) -> list[str]:
    """Read raw entries from a domain list file (blank/``#`` lines skipped)."""
    entries: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = line.strip()
        if entry and not entry.startswith(("#", "!")):
            entries.append(entry)
    return entries


def _collect_inputs(args: argparse.Namespace) -> list[str] | None:
    """Gather raw inputs from positional domains plus ``--file``; None on I/O error."""
    raw_inputs = list(args.domains)
    if args.file is None:
        return raw_inputs
    try:
        raw_inputs.extend(_read_file_inputs(args.file))
    except OSError as exc:
        print(f"error: cannot read {args.file}: {exc}", file=sys.stderr)
        return None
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


def _read_blocklist(path: Path) -> list[str] | None:
    """Read blocklist lines, or None (error already printed) on failure."""
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 on success, 1 on bad input, 2 on I/O errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domains", nargs="*", help="domain, ||domain^ rule, or URL to add")
    parser.add_argument("--file", type=Path, help="file with one domain per line")
    parser.add_argument("--blocklist", type=Path, default=DEFAULT_BLOCKLIST, help="blocklist file")
    parser.add_argument("--dry-run", action="store_true", help="show what would be added")
    parser.add_argument(
        "--no-check-alive",
        action="store_true",
        help="skip the DNS existence check (offline use)",
    )
    args = parser.parse_args(argv)

    raw_inputs = _collect_inputs(args)
    if raw_inputs is None:
        return 2
    if not raw_inputs:
        parser.error("give at least one domain or a --file with domains")

    normalized, errors = _normalize_inputs(raw_inputs)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1

    normalized = _apply_alive_gate(args.no_check_alive, normalized)
    if not normalized:
        print("Nothing to add.")
        return 0

    lines = _read_blocklist(args.blocklist)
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
        args.blocklist.write_text("\n".join(new_lines) + "\n", encoding="utf-8", newline="\n")
        print(f"Added {len(added)} domain(s) to {args.blocklist}:")
    for domain in added:
        print(f"  ||{domain}^")
    if not args.dry_run:
        print("Verify with: python tools/validate_blocklist.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
