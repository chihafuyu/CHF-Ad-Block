"""Tests for tools/pr_summary.py. No network access."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("pr_summary", ROOT / "tools" / "pr_summary.py")
assert _spec is not None and _spec.loader is not None
pr_summary = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = pr_summary
_spec.loader.exec_module(pr_summary)

BASE = [
    "[Adblock Plus]",
    "! Title: Example",
    "! Number of entries: 2",
    "!",
    "",
    "||a.example.com^",
    "||b.example.com^",
]

HEAD = [
    "[Adblock Plus]",
    "! Title: Example",
    "! Number of entries: 3",
    "!",
    "",
    "||a.example.com^",
    "||c.example.com^",
    "||d.example.com^",
]


def test_diff_blocklist_domains_added_and_removed() -> None:
    added, removed = pr_summary.diff_blocklist_domains(BASE, HEAD)
    assert added == ["c.example.com", "d.example.com"]
    assert removed == ["b.example.com"]


def test_format_pr_body_includes_net_diff_and_latest_report() -> None:
    body = pr_summary.format_pr_body(
        ["c.example.com", "d.example.com"],
        [],
        "### CHF-Ad-Block: domain processing result\n\n**Added (1):**\n- `d.example.com`\n",
    )
    assert "**Net added in this PR (2):**" in body
    assert "- `c.example.com`" in body
    assert "- `d.example.com`" in body
    assert "**Latest run:**" in body
    assert "**Added (1):**" in body


def test_format_pr_body_caps_large_domain_lists() -> None:
    domains = [f"d{i:03d}.example.com" for i in range(120)]
    body = pr_summary.format_pr_body(domains, [])
    assert "**Net added in this PR (120):**" in body
    assert "- ... and 20 more" in body


def test_format_pr_body_no_changes() -> None:
    body = pr_summary.format_pr_body([], [])
    assert "No net domain changes relative to the base branch." in body


def test_main_writes_pr_body_and_handles_missing_file(tmp_path: Path) -> None:
    base_file = tmp_path / "base.txt"
    head_file = tmp_path / "head.txt"
    report_file = tmp_path / "report.md"
    out_file = tmp_path / "pr-body.md"
    base_file.write_text("\n".join(BASE) + "\n", encoding="utf-8")
    head_file.write_text("\n".join(HEAD) + "\n", encoding="utf-8")
    report_file.write_text("### Latest\n\nok\n", encoding="utf-8")

    rc = pr_summary.main(
        [
            "--base",
            str(base_file),
            "--head",
            str(head_file),
            "--latest-report",
            str(report_file),
            "--output",
            str(out_file),
        ]
    )
    assert rc == 0
    written = out_file.read_text(encoding="utf-8")
    assert "**Net added in this PR (2):**" in written
    assert "**Net removed in this PR (1):**" in written
    assert "### Latest" in written

    missing_rc = pr_summary.main(
        [
            "--base",
            str(tmp_path / "missing.txt"),
            "--head",
            str(head_file),
            "--output",
            str(out_file),
        ]
    )
    assert missing_rc == 2
