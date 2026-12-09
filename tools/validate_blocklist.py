"""Validate ``CHF-Ad-Block.txt`` against the AdGuard ``||domain^`` contract.

The blocklist is intentionally boring so it stays trivial to parse
on constrained targets (e.g. an ESP32): exactly one lowercase domain per
rule, no HOSTS lines, no ``$app``/path/regex/exception/IP/wildcard rules.
Rules form a single alphabetically sorted list with no section comments.

Usage::

    python tools/validate_blocklist.py [--fix-entries] [PATH]

Exits ``0`` when valid, ``1`` on validation errors, ``2`` on read errors.
"""

from __future__ import annotations

import argparse
import os
import re
import stat
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BLOCKLIST = REPO_ROOT / "CHF-Ad-Block.txt"

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9_](?:[a-z0-9_\-]{0,61}[a-z0-9_])?\.)+"
    r"[a-z0-9_](?:[a-z0-9_\-]{0,61}[a-z0-9_])?$"
)
RULE_RE = re.compile(r"^\|\|([a-z0-9._\-]+)\^$")
REQUIRED_METADATA = (
    "Title",
    "Description",
    "Expires",
    "Homepage",
    "Issues",
    "License",
    "Last modified",
    "Version",
    "Syntax",
    "Number of entries",
)
SUBSCRIPTION_MARKER = "[Adblock Plus]"
MAX_LINE_LENGTH = 256  # keeps the file parseable with a small fixed line buffer (e.g. ESP32)


def is_valid_domain(domain: str) -> bool:
    """Return True for a plain lowercase hostname.

    IP literals are rejected via their all-numeric final label (which also
    rejects pseudo-IPs such as ``999.999.999.999``).
    """
    if not DOMAIN_RE.match(domain):
        return False
    return not domain.rsplit(".", 1)[1].isdigit()


def _line_format_errors(line: str, lineno: int) -> list[str]:
    """Checks that apply to every physical line, whatever its kind."""
    errors: list[str] = []
    if len(line) > MAX_LINE_LENGTH:
        errors.append(f"line {lineno}: longer than {MAX_LINE_LENGTH} characters")
    if "\t" in line:
        errors.append(f"line {lineno}: contains a tab character")
    if line != line.rstrip():
        errors.append(f"line {lineno}: trailing whitespace")
    return errors


def _rule_errors(
    stripped: str, lineno: int, seen: dict[str, int], previous: str | None
) -> tuple[list[str], str | None]:
    """Validate one rule line; return its errors and its domain (if any)."""
    match = RULE_RE.match(stripped)
    if match is None:
        return [f"line {lineno}: not a ||domain^ rule: {stripped!r}"], previous
    domain = match.group(1)
    errors: list[str] = []
    if not is_valid_domain(domain):
        errors.append(f"line {lineno}: invalid domain or IP literal: {domain!r}")
    if domain in seen:
        errors.append(
            f"line {lineno}: duplicate domain {domain!r} (first seen on line {seen[domain]})"
        )
    else:
        seen[domain] = lineno
    if previous is not None and domain < previous:
        errors.append(
            f"line {lineno}: rules must be sorted alphabetically ({domain!r} after {previous!r})"
        )
    return errors, domain


def _record_metadata(metadata: dict[str, str], stripped: str) -> None:
    """Store a ``! Key: Value`` line in *metadata* (lines without ':' are ignored)."""
    if ":" not in stripped:
        return
    key, value = stripped[1:].split(":", 1)
    metadata[key.strip()] = value.strip()


def _entries_errors(metadata: dict[str, str], rules: int) -> list[str]:
    """Check the declared ``! Number of entries:`` against the actual rule count."""
    declared = metadata.get("Number of entries")
    if declared is None:
        return []
    try:
        declared_count = int(declared)
    except ValueError:
        return [f"! Number of entries is not an integer: {declared!r}"]
    if declared_count != rules:
        return [f"! Number of entries is {declared_count} but the file has {rules} rules"]
    return []


def validate_text(text: str) -> list[str]:
    """Return a list of validation errors; an empty list means valid."""
    errors: list[str] = []
    if text.startswith("\ufeff"):
        errors.append("file starts with a UTF-8 BOM")
    if "\r" in text:
        errors.append("file contains CR/CRLF line endings; use LF only")
    if text and not text.endswith("\n"):
        errors.append("file does not end with a newline")

    seen: dict[str, int] = {}
    metadata: dict[str, str] = {}
    in_metadata = True
    previous: str | None = None
    first_content_seen = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        errors.extend(_line_format_errors(line, lineno))
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == SUBSCRIPTION_MARKER and not first_content_seen:
            first_content_seen = True
            continue
        first_content_seen = True
        if stripped.startswith("!"):
            if in_metadata:
                _record_metadata(metadata, stripped)
            continue
        in_metadata = False
        if stripped.startswith("#"):
            errors.append(
                f"line {lineno}: comment/section lines are not allowed (single sorted list)"
            )
            continue
        rule_errors, previous = _rule_errors(stripped, lineno, seen, previous)
        errors.extend(rule_errors)

    rules = count_rules(text)
    for key in REQUIRED_METADATA:
        if key not in metadata:
            errors.append(f"missing required metadata field: ! {key}:")
    errors.extend(_entries_errors(metadata, rules))
    if rules == 0:
        errors.append("file contains no rules")
    return errors


def _count_rule_lines(lines: list[str]) -> int:
    """Count ``||domain^`` rule lines in *lines*."""
    return sum(1 for line in lines if RULE_RE.match(line.strip()))


def count_rules(text: str) -> int:
    """Return how many lines are ``||domain^`` rules."""
    return _count_rule_lines(text.splitlines())


def read_text_file(path: Path) -> str | None:
    """Read *path* as UTF-8 text, or None (error already printed) on failure."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None


def read_lines(path: Path) -> list[str] | None:
    """Read *path* and split it into lines, or None on failure."""
    text = read_text_file(path)
    return None if text is None else text.splitlines()


def write_text_atomic(path: Path, text: str) -> None:
    """Write *text* to *path* atomically via a temporary file in the same directory.

    The previous content survives any failure before the rename. Raises
    ``OSError`` on failure (the temporary file is cleaned up).
    """
    descriptor, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            descriptor = -1  # the stream owns the descriptor from here on
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except OSError:
            mode = 0o644
        tmp_path.chmod(mode)
        os.replace(tmp_path, path)
    except BaseException:
        if descriptor != -1:
            os.close(descriptor)
        tmp_path.unlink(missing_ok=True)
        raise


def write_blocklist_lines(path: Path, lines: list[str]) -> bool:
    """Write blocklist *lines* atomically; False (error printed) on I/O failure."""
    try:
        write_text_atomic(path, "\n".join(lines) + "\n")
    except OSError as exc:
        print(f"error: cannot write {path}: {exc}", file=sys.stderr)
        return False
    return True


def write_report(path: Path, text: str) -> bool:
    """Write a report file (creating parent directories); False on I/O error."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, text)
    except OSError as exc:
        print(f"error: cannot write {path}: {exc}", file=sys.stderr)
        return False
    return True


ENTRY_COUNT_RE = re.compile(r"^! Number of entries:.*$")
LAST_MODIFIED_RE = re.compile(r"^! Last modified:.*$")
VERSION_RE = re.compile(r"^! Version:.*$")
_MONTH_ABBRS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def format_last_modified(now: datetime) -> str:
    """Format *now* as ``06 Dec 2026 02:08 UTC`` (locale-independent)."""
    month = _MONTH_ABBRS[now.month - 1]
    return f"{now.day:02d} {month} {now.year} {now.hour:02d}:{now.minute:02d} UTC"


def format_version(now: datetime) -> str:
    """Format *now* as a dotted version stamp, e.g. ``2026.1206.0208.41``."""
    return (
        f"{now.year}.{now.month:02d}{now.day:02d}.{now.hour:02d}{now.minute:02d}.{now.second:02d}"
    )


def refresh_header(lines: list[str], now: datetime | None = None) -> bool:
    """Rewrite entries-count and timestamp header lines in *lines* (in place).

    Only lines that already exist are touched: ``! Number of entries:``
    gets the actual rule count, ``! Last modified:`` and ``! Version:``
    get *now* (current UTC time when omitted). Returns True if any line
    changed. Shared by every tool that writes the blocklist, so the
    pro-format header never goes stale.
    """
    if now is None:
        stamp = datetime.now(UTC)
    elif now.tzinfo is None:
        stamp = now.replace(tzinfo=UTC)
    else:
        stamp = now.astimezone(UTC)
    rule_count = _count_rule_lines(lines)
    replacements = (
        (ENTRY_COUNT_RE, f"! Number of entries: {rule_count}"),
        (LAST_MODIFIED_RE, f"! Last modified: {format_last_modified(stamp)}"),
        (VERSION_RE, f"! Version: {format_version(stamp)}"),
    )
    changed = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        for pattern, replacement in replacements:
            if pattern.match(stripped) and stripped != replacement:
                lines[index] = replacement
                changed = True
    return changed


def refresh_header_text(text: str, now: datetime | None = None) -> tuple[str, bool]:
    """Refresh the header fields in *text*; return ``(new_text, changed)``.

    The text is normalized to LF endings with a trailing newline when a
    rewrite happens. When no header line needs changing, *text* is
    returned unchanged.
    """
    lines = text.splitlines()
    if not refresh_header(lines, now):
        return text, False
    return "\n".join(lines) + "\n", True


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: validate the blocklist and print a one-line summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=DEFAULT_BLOCKLIST,
        help=f"blocklist to validate (default: {DEFAULT_BLOCKLIST})",
    )
    parser.add_argument(
        "--fix-entries",
        action="store_true",
        help="refresh ! Number of entries and header timestamps before validating",
    )
    args = parser.parse_args(argv)
    text = read_text_file(args.path)
    if text is None:
        return 2

    if args.fix_entries:
        text, changed = refresh_header_text(text)
        if changed:
            try:
                write_text_atomic(args.path, text)
            except OSError as exc:
                print(f"error: cannot write {args.path}: {exc}", file=sys.stderr)
                return 2
            print(f"Updated header in {args.path}")

    errors = validate_text(text)
    if errors:
        for error in errors[:50]:
            print(f"error: {error}", file=sys.stderr)
        if len(errors) > 50:
            print(f"error: ... and {len(errors) - 50} more error(s)", file=sys.stderr)
        return 1

    rules = count_rules(text)
    size = len(text.encode("utf-8"))
    print(f"OK: {args.path} ({rules} rules, {size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
