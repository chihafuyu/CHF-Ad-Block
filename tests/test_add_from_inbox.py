"""Tests for tools/add_from_inbox.py. No network access."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "add_from_inbox", ROOT / "tools" / "add_from_inbox.py"
)
assert _spec is not None and _spec.loader is not None
inbox = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = inbox
_spec.loader.exec_module(inbox)

SAMPLE = [
    "[Adblock Plus]",
    "! Title: Example",
    "! Number of entries: 2",
    "!",
    "",
    "||a.example.com^",
    "||b.example.com^",
]


# --- extract_candidates -----------------------------------------------------


def test_extract_plain_lines() -> None:
    text = "ads.example.com\n\n# a comment\nhttps://tracker.example.net/x\n"
    assert inbox.extract_candidates(text) == ["ads.example.com", "https://tracker.example.net/x"]


def test_extract_issue_form_section_only() -> None:
    text = (
        "<!-- instructions -->\n"
        "### Domains to add\n\n"
        "ads.example.com\n"
        "||tracker.example.net^\n\n"
        "### Notes\n\n"
        "this looks-like-a-domain.example.org note\n"
    )
    assert inbox.extract_candidates(text) == ["ads.example.com", "||tracker.example.net^"]


def test_extract_splits_space_separated_single_line() -> None:
    # The workflow_dispatch form is a single-line input on GitHub, so
    # several bare domains may arrive separated by spaces/commas.
    text = "a.example.com b.example.com, c.example.com; d.example.com"
    assert inbox.extract_candidates(text) == [
        "a.example.com",
        "b.example.com",
        "c.example.com",
        "d.example.com",
    ]


def test_extract_keeps_url_line_whole_and_drops_bullets() -> None:
    text = "- a.example.com\n- https://b.example.com/x?y=1,z=2\n"
    assert inbox.extract_candidates(text) == ["a.example.com", "https://b.example.com/x?y=1,z=2"]


def test_extract_comment_mentioning_heading_does_not_start_section() -> None:
    # A comment line that merely mentions the heading phrase must not flip
    # plain (heading-less) input into section mode and swallow later lines.
    text = "# domains to add later\nfirst.example.com\n\n### Notes\nsecond.example.com\n"
    assert inbox.extract_candidates(text) == ["first.example.com", "second.example.com"]


def test_extract_false_positive_form_section_only() -> None:
    text = (
        "### Blocked domain(s)\n\n"
        "ads.example.com\n\n"
        "### What stops working?\n\n"
        "tracker.example.net is mentioned in this free text\n"
    )
    assert inbox.extract_candidates(text) == ["ads.example.com"]


# --- process_candidates -----------------------------------------------------


def test_process_mixed_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inbox, "resolves", lambda domain: domain != "dead.example.com")
    _lines, report = inbox.process_candidates(
        SAMPLE,
        [
            "c.example.com",
            "a.example.com",
            "dead.example.com",
            "not a domain!",
            "not a domain!",
            "C.example.com",
        ],
    )
    assert report == {
        "added": ["c.example.com"],
        "already_present": ["a.example.com"],
        "dead": ["dead.example.com"],
        "invalid": ["not a domain!"],
    }


def test_process_without_alive_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inbox, "resolves", lambda domain: False)
    new_lines, report = inbox.process_candidates(SAMPLE, ["dead.example.com"], check_alive=False)
    assert report["added"] == ["dead.example.com"]
    assert "||dead.example.com^" in new_lines


def test_format_report_md() -> None:
    md = inbox.format_report_md(
        {
            "added": ["a.example.com"],
            "already_present": [],
            "dead": ["b.example.com"],
            "invalid": [],
        }
    )
    assert "**Added (1):**" in md
    assert "- `a.example.com`" in md
    assert "**Does not resolve, skipped (1):**" in md


def test_format_report_md_empty() -> None:
    md = inbox.format_report_md({"added": [], "already_present": [], "dead": [], "invalid": []})
    assert "No domain candidates were found" in md


# --- main -------------------------------------------------------------------


def _write(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_main_adds_only_alive_and_writes_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write(blocklist, SAMPLE)
    queue = tmp_path / "queue.txt"
    queue.write_text(
        "### Domains to add\n\nc.example.com\ndead.example.com\n\n### Notes\n\nfree text here\n",
        encoding="utf-8",
    )
    report = tmp_path / "report.json"
    report_md = tmp_path / "report.md"
    monkeypatch.setattr(inbox, "resolves", lambda domain: domain != "dead.example.com")
    rc = inbox.main(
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
    assert "||c.example.com^" in text
    assert "||dead.example.com^" not in text
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["added"] == ["c.example.com"]
    assert data["dead"] == ["dead.example.com"]
    assert "**Added (1):**" in report_md.read_text(encoding="utf-8")


def test_main_no_added_leaves_file_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocklist = tmp_path / "CHF-Ad-Block.txt"
    _write(blocklist, SAMPLE)
    before = blocklist.read_text(encoding="utf-8")
    queue = tmp_path / "queue.txt"
    queue.write_text("a.example.com\n", encoding="utf-8")
    monkeypatch.setattr(inbox, "resolves", lambda domain: True)
    assert inbox.main(["--input", str(queue), "--blocklist", str(blocklist)]) == 0
    assert blocklist.read_text(encoding="utf-8") == before
