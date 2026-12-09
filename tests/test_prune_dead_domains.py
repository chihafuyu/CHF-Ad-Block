"""Tests for tools/prune_dead_domains.py. No network access."""

from __future__ import annotations

import importlib.util
import socket
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "prune_dead_domains", ROOT / "tools" / "prune_dead_domains.py"
)
assert _spec is not None and _spec.loader is not None
prune = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = prune
_spec.loader.exec_module(prune)

SAMPLE = [
    "[Adblock Plus]",
    "! Title: Example",
    "! Number of entries: 3",
    "! Last modified: 01 Jan 2026 00:00 UTC",
    "! Version: 2026-01-01",
    "!",
    "",
    "||a.example.com^",
    "||b.example.com^",
    "||dead.example.com^",
]


def _fail_with(errno: int) -> object:
    def fail(host: str, port: object) -> list[tuple[object, ...]]:
        raise socket.gaierror(errno, "fake resolver error")

    return fail


# --- check_domain -----------------------------------------------------------


def test_check_domain_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 0))],
    )
    assert prune.check_domain("example.com") is True


def test_check_domain_permanent_failure_is_dead(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _fail_with(11001))  # Windows WSAHOST_NOT_FOUND
    assert prune.check_domain("missing.example.com") is False
    monkeypatch.setattr(socket, "getaddrinfo", _fail_with(-2))  # POSIX EAI_NONAME
    assert prune.check_domain("missing.example.com") is False


def test_check_domain_transient_failure_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _fail_with(-3))  # EAI_AGAIN
    assert prune.check_domain("flaky.example.com") is None


def test_check_domains_preserves_order(monkeypatch: pytest.MonkeyPatch) -> None:
    outcomes = {"a.example.com": True, "b.example.com": False, "c.example.com": None}
    monkeypatch.setattr(prune, "check_domain", lambda domain: outcomes[domain])
    result = prune.check_domains(["a.example.com", "b.example.com", "c.example.com"], workers=4)
    assert result == outcomes
    assert list(result) == ["a.example.com", "b.example.com", "c.example.com"]


# --- prune_lines / main -----------------------------------------------------


def test_prune_lines_removes_dead_and_updates_count() -> None:
    frozen = datetime(2026, 12, 6, 2, 8, 41, tzinfo=UTC)
    new_lines = prune.prune_lines(SAMPLE, {"dead.example.com"}, now=frozen)
    assert "||dead.example.com^" not in new_lines
    assert "! Number of entries: 2" in new_lines
    assert "! Last modified: 06 Dec 2026 02:08 UTC" in new_lines
    assert "! Version: 2026.1206.0208.41" in new_lines
    assert new_lines[0] == "[Adblock Plus]"


def test_prune_lines_empty_dead_is_a_noop_copy() -> None:
    frozen = datetime(2030, 1, 1, tzinfo=UTC)
    new_lines = prune.prune_lines(SAMPLE, set(), now=frozen)
    assert new_lines == SAMPLE
    assert new_lines is not SAMPLE
    # No dead domains -> no header refresh side effect.
    assert "! Last modified: 01 Jan 2026 00:00 UTC" in new_lines


def _write_sample(path: Path) -> None:
    path.write_text("\n".join(SAMPLE) + "\n", encoding="utf-8")


def _fake_check(domain: str) -> bool:
    return not domain.startswith("dead")


def test_main_dry_run_does_not_modify_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    before = blocklist.read_text(encoding="utf-8")
    monkeypatch.setattr(prune, "check_domain", _fake_check)
    assert prune.main(["--blocklist", str(blocklist)]) == 0
    assert blocklist.read_text(encoding="utf-8") == before


def test_main_apply_removes_dead_and_writes_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write_sample(blocklist)
    report = tmp_path / "dead.txt"
    monkeypatch.setattr(prune, "check_domain", _fake_check)
    assert prune.main(["--blocklist", str(blocklist), "--apply", "--report", str(report)]) == 0
    text = blocklist.read_text(encoding="utf-8")
    assert "||dead.example.com^" not in text
    assert "! Number of entries: 2" in text
    assert report.read_text(encoding="utf-8") == "dead.example.com\n"
