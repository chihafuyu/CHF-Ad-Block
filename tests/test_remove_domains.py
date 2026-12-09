"""Tests for tools/remove_domains.py. No network access."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "remove_domains", ROOT / "tools" / "remove_domains.py"
)
assert _spec is not None and _spec.loader is not None
remove = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = remove
_spec.loader.exec_module(remove)

FROZEN = datetime(2026, 12, 6, 2, 8, 41, tzinfo=UTC)
SAMPLE = [
    "[Adblock Plus]",
    "! Title: Example",
    "! Number of entries: 3",
    "! Last modified: 01 Jan 2026 00:00 UTC",
    "! Version: 2026-01-01",
    "",
    "||a.example.com^",
    "||b.example.com^",
    "||c.example.com^",
]


def test_process_removal_mixed_candidates() -> None:
    new_lines, report = remove.process_removal(
        SAMPLE,
        [
            "b.example.com",
            "missing.example.com",
            "not a domain!",
            "not a domain!",
            "B.example.com",
        ],
        now=FROZEN,
    )
    assert report == {
        "removed": ["b.example.com"],
        "not_present": ["missing.example.com"],
        "invalid": ["not a domain!"],
    }
    assert "||b.example.com^" not in new_lines
    assert "! Number of entries: 2" in new_lines
    assert "! Last modified: 06 Dec 2026 02:08 UTC" in new_lines
    assert "! Version: 2026.1206.0208.41" in new_lines


def test_process_removal_no_match_keeps_lines() -> None:
    new_lines, report = remove.process_removal(SAMPLE, ["missing.example.com"])
    assert new_lines == SAMPLE
    assert report["removed"] == []
    assert report["not_present"] == ["missing.example.com"]


def test_format_report_md() -> None:
    md = remove.format_report_md(
        {"removed": ["a.example.com"], "not_present": [], "invalid": ["x"]}
    )
    assert "**Removed (1):**" in md
    assert "- `a.example.com`" in md
    assert "**Invalid, skipped (1):**" in md


def test_main_removes_and_writes_reports(tmp_path: Path) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    blocklist.write_text("\n".join(SAMPLE) + "\n", encoding="utf-8")
    queue = tmp_path / "queue.txt"
    queue.write_text(
        "### Blocked domain(s)\n\nb.example.com\n\n### What stops working?\n\nsome app text\n",
        encoding="utf-8",
    )
    report = tmp_path / "report.json"
    report_md = tmp_path / "report.md"
    rc = remove.main(
        [
            "--input",
            str(queue),
            "--blocklist",
            str(blocklist),
            "--report",
            str(report),
            "--report-md",
            str(report_md),
        ]
    )
    assert rc == 0
    text = blocklist.read_text(encoding="utf-8")
    assert "||b.example.com^" not in text
    assert "! Number of entries: 2" in text
    assert json.loads(report.read_text(encoding="utf-8"))["removed"] == ["b.example.com"]
    assert "**Removed (1):**" in report_md.read_text(encoding="utf-8")


def test_main_noop_leaves_file_unchanged(tmp_path: Path) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    blocklist.write_text("\n".join(SAMPLE) + "\n", encoding="utf-8")
    before = blocklist.read_text(encoding="utf-8")
    queue = tmp_path / "queue.txt"
    queue.write_text("### Blocked domain(s)\n\nmissing.example.com\n", encoding="utf-8")
    assert remove.main(["--input", str(queue), "--blocklist", str(blocklist)]) == 0
    assert blocklist.read_text(encoding="utf-8") == before
