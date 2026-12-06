"""Remove dead domains from CHF-Ad-Block.txt.

A domain counts as dead only when DNS permanently does not have it
(NXDOMAIN-style errors). Transient resolver failures are treated as
"unknown" and kept, so one flaky network moment cannot delete live
entries. HTTP/HTTPS is never probed: a domain that resolves is kept even
if it serves no web page, because apps may still use it via DNS alone.

Dry-run by default — nothing is written unless ``--apply`` is given:

    python tools/prune_dead_domains.py
    python tools/prune_dead_domains.py --report dead_domains.txt
    python tools/prune_dead_domains.py --apply --workers 20

After applying, verify with ``python tools/validate_blocklist.py``.
"""

# Standalone script: the small duplicated file-reading helper shared with
# add_domain.py is intentional, so each tool runs on its own.
# pylint: disable=duplicate-code
from __future__ import annotations

import argparse
import re
import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# pylint: disable-next=wrong-import-position
from validate_blocklist import refresh_header  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"
RULE_RE = re.compile(r"^\|\|([a-z0-9._\-]+)\^$")
# Resolution errors that mean "this name does not exist" (permanent), as
# opposed to transient failures where the domain must be kept. Values cover
# POSIX EAI_* codes and their Windows WSA equivalents (11001/11004).
_PERMANENT_ERRNOS = frozenset(
    {getattr(socket, "EAI_NONAME", -2), getattr(socket, "EAI_NODATA", -5), -2, -5, 11001, 11004}
)


def check_domain(domain: str) -> bool | None:
    """Classify *domain*: True = resolves, False = permanently gone, None = unknown.

    ``None`` (kept by callers) covers transient resolver failures, so a
    momentary network/DNS hiccup can never cause a deletion.
    """
    try:
        infos = socket.getaddrinfo(domain, None)
    except socket.gaierror as exc:
        return False if exc.errno in _PERMANENT_ERRNOS else None
    except (UnicodeError, ValueError):
        return False
    except OSError:
        return None
    return bool(infos)


def check_domains(domains: list[str], workers: int) -> dict[str, bool | None]:
    """Classify every domain, preserving input order in the result."""
    if workers == 1:
        return {domain: check_domain(domain) for domain in domains}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        values = list(executor.map(check_domain, domains))
    return dict(zip(domains, values, strict=True))


def prune_lines(lines: list[str], dead: set[str], now: datetime | None = None) -> list[str]:
    """Drop rules for *dead* domains and refresh the header fields."""
    kept: list[str] = []
    for line in lines:
        match = RULE_RE.match(line.strip())
        if match and match.group(1) in dead:
            continue
        kept.append(line)
    refresh_header(kept, now)
    return kept


def _extract_domains(lines: list[str]) -> list[str]:
    """Return rule domains in file order."""
    domains: list[str] = []
    for line in lines:
        match = RULE_RE.match(line.strip())
        if match:
            domains.append(match.group(1))
    return domains


def _read_lines(path: Path) -> list[str] | None:
    """Read file lines, or None (error already printed) on failure."""
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None


def _workers_value(value: str) -> int:
    """argparse type for a bounded positive worker count."""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid worker count: {value!r}") from exc
    if not 1 <= number <= 100:
        raise argparse.ArgumentTypeError("workers must be between 1 and 100")
    return number


def _write_report(path: Path, dead: list[str]) -> bool:
    """Write dead domains to *path*, one per line. False on I/O error."""
    try:
        path.write_text("".join(d + "\n" for d in dead), encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"error: cannot write {path}: {exc}", file=sys.stderr)
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 on completion, 2 on I/O errors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocklist", type=Path, default=DEFAULT_BLOCKLIST, help="blocklist file")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually remove dead domains (default: dry-run report only)",
    )
    parser.add_argument(
        "--report", type=Path, default=None, help="also write dead domains to this file"
    )
    parser.add_argument(
        "--workers",
        type=_workers_value,
        default=20,
        help="parallel DNS workers, 1-100 (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    lines = _read_lines(args.blocklist)
    if lines is None:
        return 2
    domains = _extract_domains(lines)
    results = check_domains(domains, args.workers)
    dead = [d for d in domains if results[d] is False]
    unknown = [d for d in domains if results[d] is None]
    alive = len(domains) - len(dead) - len(unknown)
    print(
        f"Checked {len(domains)} domains: {alive} alive, {len(dead)} dead, "
        f"{len(unknown)} unknown (kept)"
    )
    for domain in dead:
        print(f"dead: ||{domain}^")
    for domain in unknown:
        print(f"unknown, kept: ||{domain}^")

    if args.report is not None and not _write_report(args.report, dead):
        return 2
    if not dead:
        print("Nothing to prune.")
        return 0
    if not args.apply:
        print("Dry run only: re-run with --apply to remove the dead domains above.")
        return 0

    new_lines = prune_lines(lines, set(dead))
    args.blocklist.write_text("\n".join(new_lines) + "\n", encoding="utf-8", newline="\n")
    print(f"Removed {len(dead)} dead domain(s) from {args.blocklist}.")
    print("Verify with: python tools/validate_blocklist.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
