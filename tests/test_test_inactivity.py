"""Tests for test_inactivity.py. No network access: HTTP/DNS are faked."""

from __future__ import annotations

import importlib.util
import socket
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("test_inactivity", ROOT / "test_inactivity.py")
assert _spec is not None and _spec.loader is not None
ti = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ti  # dataclasses look their module up in sys.modules
_spec.loader.exec_module(ti)


class FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


# --- load_domains -----------------------------------------------------------


def test_load_domains_skips_comments_and_dedupes(tmp_path: Path) -> None:
    path = tmp_path / "domains.txt"
    path.write_text("# comment\nExample.COM\n\nexample.com\nexample.org\n", encoding="utf-8")
    assert ti.load_domains(path) == ["example.com", "example.org"]


def test_load_domains_rejects_invalid_lines(tmp_path: Path) -> None:
    path = tmp_path / "domains.txt"
    path.write_text("example.com\nnot a domain!\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid domain"):
        ti.load_domains(path)


def test_load_domains_rejects_ip_literal_and_numeric_tld(tmp_path: Path) -> None:
    path = tmp_path / "domains.txt"
    path.write_text("192.0.2.1\nexample.123\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid domain"):
        ti.load_domains(path)


def test_load_domains_accepts_underscore_labels(tmp_path: Path) -> None:
    # Parity with tools/validate_blocklist: underscore labels exist in the
    # wild (and in this blocklist), so candidates using them must load.
    path = tmp_path / "domains.txt"
    path.write_text("a_b.example.com\n", encoding="utf-8")
    assert ti.load_domains(path) == ["a_b.example.com"]


def test_load_domains_rejects_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "domains.txt"
    path.write_text("\n# only a comment\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no domains"):
        ti.load_domains(path)


# --- format_datetime --------------------------------------------------------


def test_format_datetime_handles_every_shape() -> None:
    assert ti.format_datetime(None) == "unknown"
    assert ti.format_datetime("") == "unknown"
    assert ti.format_datetime("2020-01-02") == "2020-01-02"
    assert ti.format_datetime(datetime(2020, 1, 2, 3, 4, 5)) == "2020-01-02 03:04:05"
    assert ti.format_datetime([datetime(2020, 1, 2), None]) == "2020-01-02 00:00:00, unknown"
    assert ti.format_datetime([]) == "unknown"
    assert ti.format_datetime(42) == "42"


# --- check_http -------------------------------------------------------------


def test_check_http_returns_status(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        seen["method"] = request.get_method()  # type: ignore[attr-defined]
        seen["timeout"] = str(timeout)
        return FakeResponse(200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert ti.check_http("example.com") == "200 - OK"
    assert seen == {"method": "HEAD", "timeout": "5.0"}


def test_check_http_treats_error_status_as_response(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", hdrs=None, fp=None)  # type: ignore[attr-defined]

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert ti.check_http("example.com") == "403 - Forbidden"


def test_check_http_falls_back_to_get_on_405(monkeypatch: pytest.MonkeyPatch) -> None:
    methods: list[str] = []

    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        method = request.get_method()  # type: ignore[attr-defined]
        methods.append(method)
        if method == "HEAD":
            raise urllib.error.HTTPError(
                request.full_url, 405, "Method Not Allowed", hdrs=None, fp=None
            )  # type: ignore[attr-defined]
        return FakeResponse(200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert ti.check_http("example.com") == "200 - OK"
    assert methods == ["HEAD", "GET"]


def test_check_http_reports_connection_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        raise urllib.error.URLError("name or service not known")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert ti.check_http("example.com") == "Unable to connect (name or service not known)"


# --- check_dns --------------------------------------------------------------


def test_check_dns_dedupes_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: object) -> list[tuple[object, ...]]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.2", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 0)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert ti.check_dns("example.com") == "192.0.2.1, 192.0.2.2"


def test_check_dns_reports_unresolvable(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: object) -> list[tuple[object, ...]]:
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert ti.check_dns("nope.example").startswith("Domain does not resolve")


# --- WHOIS / check_domain ---------------------------------------------------


class FakeWhois:
    def whois(self, domain: str) -> SimpleNamespace:
        return SimpleNamespace(
            creation_date=datetime(2010, 5, 4, 3, 2, 1),
            expiration_date=[datetime(2030, 5, 4), None],
        )


def test_check_whois_formats_dates() -> None:
    assert ti.check_whois("example.com", FakeWhois()) == (
        "WHOIS Creation Date: 2010-05-04 03:02:01",
        "WHOIS Expiry Date: 2030-05-04 00:00:00, unknown",
    )


def test_check_whois_swallows_lookup_errors() -> None:
    class Boom:
        def whois(self, domain: str) -> None:
            raise RuntimeError("boom")

    assert ti.check_whois("example.com", Boom()) == ("WHOIS: lookup failed (RuntimeError)",)


def test_check_domain_survives_a_failing_dns_check(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(domain: str) -> str:
        raise RuntimeError("resolver exploded")

    monkeypatch.setattr(ti, "check_dns", boom)
    monkeypatch.setattr(ti, "check_http", lambda domain, timeout=5.0: "200 - OK")
    result = ti.check_domain("example.com", include_whois=False)
    assert result.dns == "Domain does not resolve"
    assert result.dns_ok is False
    assert result.http == "200 - OK"
    assert result.whois == ()


def test_check_domain_marks_resolving_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ti, "check_dns", lambda domain: "192.0.2.1")
    monkeypatch.setattr(ti, "check_http", lambda domain, timeout=5.0: "Unable to connect (refused)")
    result = ti.check_domain("ads.example.com", include_whois=False)
    # HTTP unreachable does not matter: the domain exists if DNS resolves.
    assert result.dns_ok is True


def test_check_domain_without_whois_module_reports_skip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ti, "check_dns", lambda domain: "192.0.2.1")
    monkeypatch.setattr(ti, "check_http", lambda domain, timeout=5.0: "200 - OK")
    result = ti.check_domain("example.com", whois_module=None, include_whois=True)
    assert result.whois == (ti.WHOIS_SKIPPED,)


def test_write_validated_domains(tmp_path: Path) -> None:
    results = [
        ti.DomainResult("a.example.com", dns="192.0.2.1", http="", whois=(), dns_ok=True),
        ti.DomainResult("b.example.com", dns="Domain does not resolve", http="", whois=()),
    ]
    path = tmp_path / "validated.txt"
    assert ti.write_validated_domains(results, path) == 1
    assert path.read_text(encoding="utf-8") == "a.example.com\n"


# --- main -------------------------------------------------------------------


def test_main_missing_domain_file_returns_2(tmp_path: Path) -> None:
    assert ti.main(["--domains", str(tmp_path / "missing.txt")]) == 2


def test_main_end_to_end_writes_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    domains = tmp_path / "domains.txt"
    domains.write_text("example.com\n", encoding="utf-8")
    output = tmp_path / "log.txt"
    monkeypatch.setattr(ti, "check_dns", lambda domain: "192.0.2.1")
    monkeypatch.setattr(ti, "check_http", lambda domain, timeout=5.0: "200 - OK")
    rc = ti.main(["--domains", str(domains), "--output", str(output), "--no-whois"])
    assert rc == 0
    text = output.read_text(encoding="utf-8")
    assert "Timestamp:" in text
    assert "Domain: example.com" in text
    assert "DNS Resolution: 192.0.2.1" in text
    assert "HTTP Status Code: 200 - OK" in text


def test_main_validated_output_lists_only_resolving_domains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    domains = tmp_path / "domains.txt"
    domains.write_text("example.com\nmissing.example\n", encoding="utf-8")
    output = tmp_path / "log.txt"
    validated = tmp_path / "validated_domains.txt"

    def fake_dns(domain: str) -> str:
        return "192.0.2.1" if domain == "example.com" else "Domain does not resolve (gaierror)"

    monkeypatch.setattr(ti, "check_dns", fake_dns)
    monkeypatch.setattr(ti, "check_http", lambda domain, timeout=5.0: "Unable to connect (refused)")
    rc = ti.main(
        [
            "--domains",
            str(domains),
            "--output",
            str(output),
            "--validated-output",
            str(validated),
            "--no-whois",
        ]
    )
    assert rc == 0
    # Plain one-per-line list, directly usable by tools/add_domain.py --file.
    assert validated.read_text(encoding="utf-8") == "example.com\n"
    # The human log still covers every candidate.
    log_text = output.read_text(encoding="utf-8")
    assert "Domain: example.com" in log_text
    assert "Domain: missing.example" in log_text


def test_main_rejects_output_same_as_domains(tmp_path: Path) -> None:
    domains = tmp_path / "domains.txt"
    domains.write_text("example.com\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        ti.main(["--domains", str(domains), "--output", str(domains), "--no-whois"])
    # The candidate file must survive the rejected run untouched.
    assert domains.read_text(encoding="utf-8") == "example.com\n"


def test_main_unwritable_output_returns_2(tmp_path: Path) -> None:
    domains = tmp_path / "domains.txt"
    domains.write_text("example.com\n", encoding="utf-8")
    missing_dir_output = tmp_path / "no-such-dir" / "log.txt"
    rc = ti.main(["--domains", str(domains), "--output", str(missing_dir_output), "--no-whois"])
    assert rc == 2


def test_main_rejects_validated_output_same_as_log(tmp_path: Path) -> None:
    domains = tmp_path / "domains.txt"
    domains.write_text("example.com\n", encoding="utf-8")
    same = tmp_path / "log.txt"
    with pytest.raises(SystemExit):
        ti.main(
            [
                "--domains",
                str(domains),
                "--output",
                str(same),
                "--validated-output",
                str(same),
                "--no-whois",
            ]
        )
