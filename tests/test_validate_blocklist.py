"""Tests for tools/validate_blocklist.py and the shipped CHF-Ad-Block.txt."""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "validate_blocklist", ROOT / "tools" / "validate_blocklist.py"
)
assert _spec is not None and _spec.loader is not None
validate_blocklist = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = validate_blocklist
_spec.loader.exec_module(validate_blocklist)

FROZEN = datetime(2026, 12, 6, 2, 8, 41, tzinfo=UTC)

VALID = (
    "[Adblock Plus]\n"
    "! Title: Example\n"
    "! Description: Example filter\n"
    "! Expires: 4 days\n"
    "! Homepage: https://example.com/\n"
    "! Issues: https://example.com/issues\n"
    "! License: https://example.com/LICENSE\n"
    "! Last modified: 01 Jan 2026 00:00 UTC\n"
    "! Version: 2026-01-01\n"
    "! Syntax: AdBlock\n"
    "! Number of entries: 2\n"
    "!\n"
    "\n"
    "||ads.example.net^\n"
    "||example.com^\n"
)


def test_valid_sample_passes() -> None:
    assert validate_blocklist.validate_text(VALID) == []


def test_comment_line_is_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID + "# SECTION\n")
    assert any("comment/section lines are not allowed" in e for e in errors)


def test_unsorted_rules_are_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID + "||aaa.example.com^\n")
    assert any("sorted alphabetically" in e for e in errors)


def test_hosts_line_is_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID + "0.0.0.0 example.org\n")
    assert any("not a ||domain^ rule" in e for e in errors)


def test_duplicate_domain_is_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID + "||example.com^\n")
    assert any("duplicate domain" in e for e in errors)


def test_ip_literal_is_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID + "||192.0.2.1^\n")
    assert any("invalid domain or IP literal" in e for e in errors)


def test_numeric_tld_and_pseudo_ip_are_rejected() -> None:
    for bad in ("||example.123^\n", "||999.999.999.999^\n"):
        errors = validate_blocklist.validate_text(VALID + bad)
        assert any("invalid domain or IP literal" in e for e in errors), bad


def test_entries_count_ignores_malformed_lines() -> None:
    # A malformed line is its own error; it must not inflate the rule count
    # compared against ! Number of entries (declared 2 == 2 valid rules).
    errors = validate_blocklist.validate_text(VALID + "0.0.0.0 example.org\n")
    assert not any("Number of entries is" in e for e in errors)


def test_write_text_atomic_success(tmp_path: Path) -> None:
    target = tmp_path / "out.txt"
    validate_blocklist.write_text_atomic(target, "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"
    assert [p.name for p in tmp_path.iterdir()] == ["out.txt"]


def test_write_text_atomic_failure_preserves_destination(tmp_path: Path) -> None:
    target = tmp_path / "out.txt"
    target.mkdir()  # replacing a file onto a directory must fail cleanly
    with pytest.raises(OSError):
        validate_blocklist.write_text_atomic(target, "hello\n")
    assert target.is_dir()
    assert [p.name for p in tmp_path.iterdir()] == ["out.txt"]


def test_wildcard_path_and_app_rules_are_rejected() -> None:
    for bad in ("||i-*.example.com^\n", "||example.com/ads^\n", "||example.com^$app=com.example\n"):
        errors = validate_blocklist.validate_text(VALID + bad)
        assert any("not a ||domain^ rule" in e for e in errors), bad


def test_uppercase_domain_is_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID + "||EXAMPLE.ORG^\n")
    assert errors


def test_tab_and_trailing_whitespace_are_rejected() -> None:
    assert any(
        "tab" in e for e in validate_blocklist.validate_text(VALID.replace("^\n", "\t^\n", 1))
    )
    assert any(
        "trailing whitespace" in e for e in validate_blocklist.validate_text(VALID + "||x.org^ \n")
    )


def test_crlf_and_missing_final_newline_are_rejected() -> None:
    assert validate_blocklist.validate_text(VALID.replace("\n", "\r\n"))
    assert validate_blocklist.validate_text(VALID.rstrip("\n"))


def test_overlong_line_is_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID + "#" + "x" * 300 + "\n")
    assert any("longer than 256" in e for e in errors)


def test_number_of_entries_mismatch_is_rejected() -> None:
    errors = validate_blocklist.validate_text(
        VALID.replace("Number of entries: 2", "Number of entries: 999")
    )
    assert any("Number of entries is 999" in e for e in errors)


def test_refresh_header_text_rewrites_wrong_value_and_timestamps() -> None:
    wrong = VALID.replace("Number of entries: 2", "Number of entries: 999")
    fixed, changed = validate_blocklist.refresh_header_text(wrong, now=FROZEN)
    assert changed is True
    assert "! Number of entries: 2" in fixed
    assert "! Last modified: 06 Dec 2026 02:08 UTC" in fixed
    assert "! Version: 2026.1206.0208.41" in fixed
    assert validate_blocklist.validate_text(fixed) == []
    again, changed_again = validate_blocklist.refresh_header_text(fixed, now=FROZEN)
    assert changed_again is False
    assert again == fixed


def test_refresh_header_text_without_header_lines_is_unchanged() -> None:
    no_header = (
        VALID.replace("! Number of entries: 2\n", "")
        .replace("! Last modified: 01 Jan 2026 00:00 UTC\n", "")
        .replace("! Version: 2026-01-01\n", "")
    )
    fixed, changed = validate_blocklist.refresh_header_text(no_header, now=FROZEN)
    assert changed is False
    assert fixed == no_header


def test_main_fix_entries_rewrites_file(tmp_path: Path) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    blocklist.write_text(
        VALID.replace("Number of entries: 2", "Number of entries: 999"), encoding="utf-8"
    )
    assert validate_blocklist.main(["--fix-entries", str(blocklist)]) == 0
    assert "! Number of entries: 2" in blocklist.read_text(encoding="utf-8")


def test_subscription_marker_only_allowed_first() -> None:
    errors = validate_blocklist.validate_text(VALID + "[Adblock Plus]\n")
    assert any("not a ||domain^ rule" in e for e in errors)


def test_missing_metadata_is_rejected() -> None:
    errors = validate_blocklist.validate_text(VALID.replace("! Version: 2026-01-01\n", ""))
    assert any("missing required metadata" in e for e in errors)


def test_shipped_blocklist_is_valid() -> None:
    text = (ROOT / "CHF-Ad-Block.txt").read_text(encoding="utf-8")
    assert validate_blocklist.validate_text(text) == []
    assert "0.0.0.0" not in text


def test_shipped_blocklist_keeps_coverage() -> None:
    """Regression pins for representative domains in each area of the list."""
    text = (ROOT / "CHF-Ad-Block.txt").read_text(encoding="utf-8")
    for rule in (
        "||hd.browser.miui.com^",  # Xiaomi area
        "||plbslog.umeng.com^",  # Umeng area
        "||internetdownloadmanager.com^",  # Internet Download Manager area
        "||ut.bench.utorrent.com^",  # uTorrent area
        "||watson.telemetry.microsoft.com^",  # Windows telemetry area
    ):
        assert rule in text, rule
    rules = validate_blocklist.count_rules(text)
    assert rules >= 1340
    assert not any(line.startswith("#") for line in text.splitlines())
