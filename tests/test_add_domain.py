"""Tests for tools/add_domain.py. No network access."""

from __future__ import annotations

import importlib.util
import socket
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("add_domain", ROOT / "tools" / "add_domain.py")
assert _spec is not None and _spec.loader is not None
add_domain = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = add_domain
_spec.loader.exec_module(add_domain)

SAMPLE = [
    "[Adblock Plus]",
    "! Title: Example",
    "! Number of entries: 3",
    "! Last modified: 01 Jan 2026 00:00 UTC",
    "! Version: 2026-01-01",
    "",
    "||a.example.com^",
    "||b.example.com^",
    "||d.example.com^",
]


# --- normalize_domain -------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example.com", "example.com"),
        ("EXAMPLE.COM", "example.com"),
        ("||ads.example.com^", "ads.example.com"),
        ("https://www.example.org/banner.js?q=1", "www.example.org"),
        ("http://example.com:8080/path", "example.com"),
        ("example.com.", "example.com"),
        ("  example.com  ", "example.com"),
    ],
)
def test_normalize_domain(raw: str, expected: str) -> None:
    assert add_domain.normalize_domain(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "not a domain", "192.0.2.1", "i-*.example.com", "||example.com/ads", "exam ple.com"],
)
def test_normalize_domain_rejects_invalid(raw: str) -> None:
    with pytest.raises(ValueError, match="invalid domain"):
        add_domain.normalize_domain(raw)


# --- insert_domains ---------------------------------------------------------


def _rules(lines: list[str]) -> list[str]:
    return [line for line in lines if line.startswith("||")]


def test_insert_keeps_alphabetical_order_and_skips_duplicates() -> None:
    new_lines, added, skipped = add_domain.insert_domains(
        SAMPLE, ["c.example.com", "a.example.com"]
    )
    assert added == ["c.example.com"]
    assert skipped == ["a.example.com"]
    assert _rules(new_lines) == [
        "||a.example.com^",
        "||b.example.com^",
        "||c.example.com^",
        "||d.example.com^",
    ]


def test_insert_at_beginning_and_end() -> None:
    new_lines, added, _skipped = add_domain.insert_domains(
        SAMPLE, ["z.example.com", "0.example.com"]
    )
    assert added == ["z.example.com", "0.example.com"]
    assert _rules(new_lines) == [
        "||0.example.com^",
        "||a.example.com^",
        "||b.example.com^",
        "||d.example.com^",
        "||z.example.com^",
    ]
    assert "! Number of entries: 5" in new_lines


def test_insert_after_last_rule_keeps_trailing_lines_after_it() -> None:
    lines = [*SAMPLE, "# footer"]
    new_lines, added, _skipped = add_domain.insert_domains(lines, ["zz.example.com"])
    assert added == ["zz.example.com"]
    assert new_lines[-2:] == ["||zz.example.com^", "# footer"]


def test_insert_refreshes_header_timestamps() -> None:
    frozen = datetime(2026, 12, 6, 2, 8, 41, tzinfo=UTC)
    new_lines, _added, _skipped = add_domain.insert_domains(SAMPLE, ["c.example.com"], now=frozen)
    assert "! Last modified: 06 Dec 2026 02:08 UTC" in new_lines
    assert "! Version: 2026.1206.0208.41" in new_lines
    assert "! Number of entries: 4" in new_lines


# --- main -------------------------------------------------------------------


def _write_sample(path: Path) -> None:
    path.write_text("\n".join(SAMPLE) + "\n", encoding="utf-8")


def test_resolves_true_and_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 0))],
    )
    assert add_domain.resolves("example.com") is True

    def fail(host: str, port: object) -> list[tuple[object, ...]]:
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert add_domain.resolves("missing.example.com") is False


def test_main_adds_domain_once(tmp_path: Path) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    args = ["--blocklist", str(blocklist), "--no-check-alive", "https://Example.COM/banner"]
    assert add_domain.main(args) == 0
    first = blocklist.read_text(encoding="utf-8")
    assert first.count("||example.com^") == 1
    assert add_domain.main(args) == 0
    assert blocklist.read_text(encoding="utf-8") == first


def test_main_rejects_invalid_input_without_writing(tmp_path: Path) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    before = blocklist.read_text(encoding="utf-8")
    assert add_domain.main(["--blocklist", str(blocklist), "192.0.2.1"]) == 1
    assert blocklist.read_text(encoding="utf-8") == before


def test_main_dry_run_does_not_write(tmp_path: Path) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    before = blocklist.read_text(encoding="utf-8")
    assert (
        add_domain.main(
            ["--blocklist", str(blocklist), "--dry-run", "--no-check-alive", "new.example.com"]
        )
        == 0
    )
    assert blocklist.read_text(encoding="utf-8") == before


def test_main_reads_domains_from_file(tmp_path: Path) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    extra = tmp_path / "more.txt"
    extra.write_text("# comment\nd1.example.com\n||d2.example.com^\n\n", encoding="utf-8")
    assert (
        add_domain.main(["--blocklist", str(blocklist), "--no-check-alive", "--file", str(extra)])
        == 0
    )
    text = blocklist.read_text(encoding="utf-8")
    assert "||d1.example.com^" in text
    assert "||d2.example.com^" in text


def test_main_skips_domain_that_does_not_resolve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    before = blocklist.read_text(encoding="utf-8")
    monkeypatch.setattr(add_domain, "resolves", lambda domain: domain != "dead.example.com")
    assert add_domain.main(["--blocklist", str(blocklist), "dead.example.com"]) == 0
    assert blocklist.read_text(encoding="utf-8") == before
    assert add_domain.main(["--blocklist", str(blocklist), "example.com", "dead.example.com"]) == 0
    text = blocklist.read_text(encoding="utf-8")
    assert "||example.com^" in text
    assert "||dead.example.com^" not in text


def test_main_no_check_alive_bypasses_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    monkeypatch.setattr(add_domain, "resolves", lambda domain: False)
    assert (
        add_domain.main(["--blocklist", str(blocklist), "--no-check-alive", "dead.example.com"])
        == 0
    )
    assert "||dead.example.com^" in blocklist.read_text(encoding="utf-8")
