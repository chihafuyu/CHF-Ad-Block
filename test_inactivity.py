"""Check listed domains for DNS resolution, HTTPS availability and WHOIS age.

The core checks use only the Python standard library, so there is nothing to
install for the DNS/HTTPS tests. WHOIS is optional: install ``python-whois`` (see
``requirements.txt``) to enable it, or pass ``--no-whois`` to skip it.

Per-domain failures never abort the run. Domains that resolve in DNS can
also be written to a separate plain list with ``--validated-output``,
ready for ``tools/add_domain.py --file``: test which candidate domains
exist first, then add only those to the blocklist. Usage::

    python test_inactivity.py [--domains PATH] [--output PATH]
                               [--validated-output PATH]
                               [--timeout SECONDS] [--no-whois]

Exit codes: ``0`` = run completed, ``2`` = domain list missing/invalid.
"""

from __future__ import annotations

import argparse
import http.client
import re
import socket
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_DOMAINS = SCRIPT_DIR / "domain_list.txt"
DEFAULT_OUTPUT = SCRIPT_DIR / "test_inactivity_log.txt"
DEFAULT_TIMEOUT = 5.0
USER_AGENT = "CHF-Ad-Block/test_inactivity 2.0"
WHOIS_SKIPPED = (
    "WHOIS: skipped (optional dependency python-whois is not installed; "
    "see requirements.txt, or pass --no-whois)"
)
DNS_FAILURE_PREFIX = "Domain does not resolve"
# Mirrors tools/validate_blocklist.DOMAIN_RE and is_valid_domain so this
# script stays runnable on its own; parity is covered by tests.
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9_](?:[a-z0-9_\-]{0,61}[a-z0-9_])?\.)+"
    r"[a-z0-9_](?:[a-z0-9_\-]{0,61}[a-z0-9_])?$"
)


def _is_valid_domain(domain: str) -> bool:
    """Return True for a plain lowercase hostname (IP literals rejected)."""
    return bool(_DOMAIN_RE.match(domain)) and not domain.rsplit(".", 1)[1].isdigit()


@dataclass(frozen=True)
class DomainResult:
    """Outcome of the DNS, HTTPS and WHOIS checks for one domain."""

    domain: str
    dns: str
    http: str
    whois: tuple[str, ...]
    dns_ok: bool = False


def load_domains(path: Path) -> list[str]:
    """Load, validate and de-duplicate domains from *path*.

    Blank lines and ``#`` comments are skipped. Raises ``ValueError``
    listing every invalid line, or when the file contains no domains.
    """
    domains: dict[str, None] = {}
    invalid: list[str] = []
    lines = path.read_text(encoding="utf-8").splitlines()
    for lineno, raw in enumerate(lines, start=1):
        entry = raw.strip().lower()
        if not entry or entry.startswith("#"):
            continue
        if _is_valid_domain(entry):
            domains.setdefault(entry)
        else:
            invalid.append(f"line {lineno}: {entry!r}")
    if invalid:
        raise ValueError(f"invalid domain(s) in {path}: " + "; ".join(invalid))
    if not domains:
        raise ValueError(f"no domains found in {path}")
    return list(domains)


def format_datetime(value: Any) -> str:
    """Format a WHOIS date value of unknown shape as text.

    ``python-whois`` is inconsistent: dates may be ``datetime`` objects, a
    list of them, strings, or ``None``. Every shape is handled here.
    """
    if value is None:
        return "unknown"
    if isinstance(value, (list, tuple)):
        if not value:
            return "unknown"
        return ", ".join(format_datetime(item) for item in value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, str):
        return value.strip() or "unknown"
    return str(value)


def check_dns(domain: str) -> str:
    """Resolve *domain* and return its addresses, or a failure message."""
    try:
        infos = socket.getaddrinfo(domain, None)
    except (OSError, UnicodeError) as exc:
        return f"{DNS_FAILURE_PREFIX} ({exc.__class__.__name__})"
    addresses = sorted({info[4][0] for info in infos})
    if not addresses:
        return DNS_FAILURE_PREFIX
    return ", ".join(addresses)


def _request_status(url: str, method: str, timeout: float) -> int:
    request = urllib.request.Request(
        url,
        method=method,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None) or response.getcode()
            return int(status)
    except urllib.error.HTTPError as exc:
        # An HTTP error status is still a successful connection.
        return int(exc.code)


def _unreachable(exc: BaseException) -> str:
    reason = getattr(exc, "reason", exc)
    message = " ".join(str(reason).split())[:120]
    return f"Unable to connect ({message})" if message else "Unable to connect"


def check_http(domain: str, timeout: float = DEFAULT_TIMEOUT) -> str:
    """Return the HTTPS status for *domain* (HEAD, with a GET fallback on 405)."""
    url = f"https://{domain}"
    try:
        status = _request_status(url, "HEAD", timeout)
        if status == http.client.METHOD_NOT_ALLOWED:
            status = _request_status(url, "GET", timeout)
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        OSError,
        TypeError,
        ValueError,
    ) as exc:
        return _unreachable(exc)
    explanation = http.client.responses.get(status, "Unknown Status")
    return f"{status} - {explanation}"


def _whois_field(info: Any, name: str) -> Any:
    """Read *name* from a WHOIS result; any access failure yields None."""
    try:
        return info.get(name) if isinstance(info, dict) else getattr(info, name, None)
    # pylint: disable-next=broad-exception-caught
    except Exception:
        return None


def check_whois(domain: str, whois_module: Any) -> tuple[str, ...]:
    """Return WHOIS creation/expiry lines for *domain* using *whois_module*."""
    try:
        info = whois_module.whois(domain)
    # python-whois raises many exception types; all mean "lookup failed" here.
    # pylint: disable-next=broad-exception-caught
    except Exception as exc:
        return (f"WHOIS: lookup failed ({exc.__class__.__name__})",)
    if info is None:
        return ("WHOIS: no data returned",)
    return (
        f"WHOIS Creation Date: {format_datetime(_whois_field(info, 'creation_date'))}",
        f"WHOIS Expiry Date: {format_datetime(_whois_field(info, 'expiration_date'))}",
    )


def import_whois() -> Any | None:
    """Import the optional ``python-whois`` module, or return ``None``."""
    try:
        # pylint: disable-next=import-outside-toplevel
        import whois  # optional dependency: imported lazily, may be absent
    except ImportError:
        return None
    return whois


def check_domain(
    domain: str,
    timeout: float = DEFAULT_TIMEOUT,
    whois_module: Any = None,
    include_whois: bool = True,
) -> DomainResult:
    """Run every check for one domain; a failing check never raises.

    The broad ``except Exception`` blocks below are deliberate: one bad
    domain must never abort a run over hundreds of domains.
    """
    # pylint: disable=broad-exception-caught
    try:
        dns = check_dns(domain)
    except Exception:
        dns = DNS_FAILURE_PREFIX
    try:
        http_status = check_http(domain, timeout)
    except Exception:
        http_status = "Unable to connect"
    # pylint: enable=broad-exception-caught
    if not include_whois:
        whois_lines: tuple[str, ...] = ()
    elif whois_module is None:
        whois_lines = (WHOIS_SKIPPED,)
    else:
        try:
            whois_lines = check_whois(domain, whois_module)
        # pylint: disable-next=broad-exception-caught
        except Exception:
            whois_lines = ("WHOIS: lookup failed",)
    return DomainResult(
        domain=domain,
        dns=dns,
        http=http_status,
        whois=whois_lines,
        dns_ok=not dns.startswith(DNS_FAILURE_PREFIX),
    )


def format_result(result: DomainResult) -> list[str]:
    """Format one result as log lines."""
    lines = [
        f"Domain: {result.domain}",
        f"DNS Resolution: {result.dns}",
        f"HTTP Status Code: {result.http}",
        *result.whois,
    ]
    return lines


def run_checks(
    domains: list[str],
    output_path: Path,
    timeout: float = DEFAULT_TIMEOUT,
    include_whois: bool = True,
    whois_module: Any = None,
) -> list[DomainResult]:
    """Check every domain, streaming results to *output_path* as they finish."""
    timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    results: list[DomainResult] = []
    with output_path.open("w", encoding="utf-8", newline="\n") as log_file:
        log_file.write(f"Timestamp: {timestamp}\n\n")
        for index, domain in enumerate(domains, start=1):
            print(f"Testing domain {index}/{len(domains)}: {domain}", file=sys.stderr)
            result = check_domain(domain, timeout, whois_module, include_whois)
            results.append(result)
            log_file.write("\n".join(format_result(result)) + "\n\n")
            log_file.flush()
    return results


def write_validated_domains(results: list[DomainResult], path: Path) -> int:
    """Write domains that resolved in DNS to *path*, one per line.

    The result is a plain list ready for ``tools/add_domain.py --file``.
    HTTP status does not affect inclusion: ad/tracking domains may serve
    no web page at all, yet still exist. Returns the number written.
    """
    domains = [result.domain for result in results if result.dns_ok]
    text = "".join(domain + "\n" for domain in domains)
    path.write_text(text, encoding="utf-8", newline="\n")
    return len(domains)


def _positive_float(value: str) -> float:
    """argparse type for a strictly positive float (timeout seconds)."""
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid timeout value: {value!r}") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("timeout must be greater than 0")
    return number


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 on completion, 2 on an unusable domain list."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domains", type=Path, default=DEFAULT_DOMAINS, help="domain list file")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="log file to write")
    parser.add_argument(
        "--validated-output",
        type=Path,
        default=None,
        help="also write domains that resolve in DNS to this file, one per line",
    )
    parser.add_argument(
        "--timeout",
        type=_positive_float,
        default=DEFAULT_TIMEOUT,
        help="per-request timeout in seconds (default: %(default)s)",
    )
    parser.add_argument("--no-whois", action="store_true", help="skip WHOIS lookups entirely")
    args = parser.parse_args(argv)
    if (
        args.validated_output is not None
        and args.validated_output.resolve() == args.output.resolve()
    ):
        parser.error("--validated-output must differ from --output")
    domains_path = args.domains.resolve()
    if args.output.resolve() == domains_path:
        parser.error("--output must differ from --domains")
    if args.validated_output is not None and args.validated_output.resolve() == domains_path:
        parser.error("--validated-output must differ from --domains")

    try:
        domains = load_domains(args.domains)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    whois_module = None if args.no_whois else import_whois()
    try:
        results = run_checks(domains, args.output, args.timeout, not args.no_whois, whois_module)
        print(f"Domain testing complete. Results saved in '{args.output}'")
        if args.validated_output is not None:
            count = write_validated_domains(results, args.validated_output)
            print(f"Validated domains saved in '{args.validated_output}' ({count} domain(s))")
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
