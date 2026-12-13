# CHF Ad-Block

Personal supplementary filter to block mobile ads, logs & tracking. It is a **supplement**, not a replacement: combine it with a major list such as Hagezi / AdGuard Base / AdGuard Mobile Ads / AdGuard DNS filter for full coverage.

The blocklist is a single file: [`CHF-Ad-Block.txt`](CHF-Ad-Block.txt), in AdGuard syntax (`||domain^` rules only).

## Subscribe / use

| File | Purpose |
| --- | --- |
| [CHF-Ad-Block.txt](https://raw.githubusercontent.com/chihafuyu/CHF-Ad-Block/refs/heads/main/CHF-Ad-Block.txt) | The filter, AdGuard syntax (`\|\|domain^` rules only). Add its raw URL as a custom filter in AdGuard (Android / iOS / browser extension / AdGuard Home). |

## Adding a domain

No hand-editing needed. Use `tools/add_domain.py` — it normalizes the input, validates it, skips domains that are already in the list, and inserts the new `||domain^` rules at their alphabetical position:

```sh
python tools/add_domain.py example.com
python tools/add_domain.py ads.example.net https://www.example.org/banner.js
python tools/add_domain.py --file more_domains.txt
python tools/add_domain.py --dry-run example.com
python tools/validate_blocklist.py
```

- Accepts a bare domain, a full URL, or a pasted `||domain^` rule. Scheme, path and port are stripped from URLs and the host is lowercased.
- `www.` is kept exactly as given, because `||www.example.com^` does not cover the bare `example.com`.
- A pasted rule must already be a pure domain rule. Path rules such as `||example.com/ads` are rejected instead of being widened to the whole domain. IP literals and wildcard hosts are rejected too.
- Domains already present anywhere in the file are rejected (reported and not added again), never duplicated. Invalid input aborts before anything is written.
- Only domains that resolve in DNS are added; non-resolving domains are reported and skipped. Pass `--no-check-alive` to skip that check (offline use).
- The header (`! Number of entries:`, `! Last modified:`, and `! Version:`) is refreshed automatically whenever domains are added. If you edit `CHF-Ad-Block.txt` by hand instead, refresh it afterwards with `python tools/validate_blocklist.py --fix-entries CHF-Ad-Block.txt` — the validator rejects a stale entries count.
- The list is a single alphabetically sorted set of rules with no section headers; new domains are inserted at their alphabetical position. With `--file`, use one domain per line (blank lines and `#` comments in that input file are ignored).

### Test candidates first, then add (recommended)

For a batch of candidate domains (ads, tracking, telemetry, ...), test which ones actually exist before adding anything:

1. Put the candidates in `domain_list.txt`, one per line.
2. Test them — `--validated-output` writes only the domains that resolve in DNS to a plain list; the full per-domain report still goes to the log file:

```sh
python test_inactivity.py --no-whois --validated-output validated_domains.txt
```

3. Review `validated_domains.txt`, then add exactly those domains and verify the blocklist:

```sh
python tools/add_domain.py --file validated_domains.txt
python tools/validate_blocklist.py
```

"Exists" means the name resolves in DNS. The HTTPS status in the log is informational only: ad/tracking domains often serve no web page (403, connection refused, timeout) and are still worth blocking as long as DNS resolves them. Domains that do not resolve are left out automatically. `validated_domains.txt` is a generated intermediate file (git-ignored); `add_domain.py` re-validates, re-checks DNS, and de-duplicates it on the way in.

### Prune dead domains already in the list

Over time, listed domains can stop existing. `tools/prune_dead_domains.py` checks every domain in `CHF-Ad-Block.txt` against DNS and removes the dead ones (refreshing the header entries count and timestamps automatically):

```sh
python tools/prune_dead_domains.py                          # dry run: report only
python tools/prune_dead_domains.py --report dead_domains.txt
python tools/prune_dead_domains.py --apply                  # actually remove them
python tools/validate_blocklist.py
```

A domain is removed only on a permanent DNS failure (NXDOMAIN-style). Transient resolver failures count as "unknown" and are always kept, and HTTP is never probed — a resolving domain is kept even if it serves no web page. The dry run is the default, so review the dead list before applying.

### Quick add from your phone (GitHub)

No PC needed — GitHub Actions does the processing. The fastest way on mobile is the issue template: open a new issue, choose **Add domain(s)**, paste one domain per line into "Domains to add", and submit. The workflow checks each domain against DNS, inserts the resolving ones into `CHF-Ad-Block.txt` on a branch, validates the result, and opens a pull request for your review — repeated submissions for the same issue, or repeated manual runs, keep updating that same pull request branch instead of opening duplicates; merging that pull request is what actually applies the domains. It then comments the outcome (added / rejected as already present / does not resolve / invalid) and the pull request link on the issue and closes it. Anyone can submit either template — submissions only ever become review pull requests, and nothing reaches the main branch without a maintainer merge.

The same flow is available from the **Actions** tab via the "Add domains" workflow's **Run workflow** button, where you paste the domains into the form instead. For either path, make sure repository Settings → Actions → General → **Workflow permissions** allows read and write access, otherwise the workflow token cannot push the branch, open the pull request, or comment on the issue. Note that the Run workflow form's domain box is a single-line GitHub input that cannot be enlarged from this repository, so separate multiple domains there with spaces or commas — or use the issue template's large text area for a one-per-line list.

### Report a false positive

If a listed domain breaks a website or app, open an issue and choose the **False positive** template, then paste the blocked domain(s) exactly as shown in the query log. The workflow checks which of them are actually in `CHF-Ad-Block.txt` and opens a removal pull request for maintainer review (later reports on the same issue update the same pull request); nothing is removed from the main branch until that pull request is merged. The workflow comments the outcome (removed / not in this list / invalid) on the issue, which stays open for discussion until the change is merged or closed by the maintainer.

As the maintainer you can skip the issue entirely: run the **Remove false-positive domains** workflow from the Actions tab, paste the domain(s) to remove (separated by spaces or commas, since that form is a single-line input), and it creates the same review pull request directly — no issue required.

### ESP32 (ESP32-S3-N16R8) use

`CHF-Ad-Block.txt` is built to be parsed by tiny firmware:

- UTF-8, LF line endings, one rule per line, final newline.
- Rules in a single alphabetical list (use a ≥256-byte line buffer and stream the file; no need to load it all into RAM — 16 MB flash / 8 MB PSRAM is far more than this file needs).
- Every rule matches exactly `||a-domain.com^`: strip the leading `||` and trailing `^`, then block that domain (and, following AdGuard semantics, its subdomains — note exact-match parsers still work because subdomain rules are kept as their own lines).
- Skip the first `[Adblock Plus]` line and the `!` metadata lines at the top of the file; there are no comment lines.
- There are no exceptions, regexes, paths, `$app` options, IP literals or wildcard hostnames to interpret.

Validate a downloaded copy before flashing it to a device:

```sh
python tools/validate_blocklist.py path/to/CHF-Ad-Block.txt
```

## Attention

If you hit anti-adblock detection, try turning off DNS filtering or use an unfiltered DNS server.

- If a website or app stops working after enabling this list, find the blocked domain responsible (for example in the AdGuard query log), temporarily allow it, and report it through the issue tracker below so the entry can be reviewed.
- This list works at domain/DNS level only, so apps that use hardcoded IP addresses or their own encrypted DNS bypass it by design — that is a limitation of DNS filtering, not a stale list.
- Overlapping domains with major lists such as HaGezi or AdGuard Base are expected and harmless; the same domain being listed twice does not change the result.

## Development

Verify the blocklist and run the test suite:

```sh
python tools/validate_blocklist.py   # format, duplicates, metadata, entries count, sorting, line length
python -m pytest -q                  # validator + add_domain + prune + test_inactivity tests
python -m ruff check . && python -m ruff format --check .
```

### Domain liveness test

`test_inactivity.py` checks the domains in `domain_list.txt` for DNS resolution, HTTPS status (HEAD, GET fallback on 405) and — optionally — WHOIS creation/expiry dates. The checks use only the Python standard library and every request has a timeout; a failing domain is reported in the log and never aborts the run.

```sh
python test_inactivity.py                     # DNS + HTTPS + WHOIS if installed
python test_inactivity.py --no-whois          # DNS + HTTPS only
python test_inactivity.py --timeout 10        # per-request timeout (default 5s)
python test_inactivity.py --domains my.txt --output out.log
python test_inactivity.py --no-whois --validated-output validated_domains.txt
```

With `--validated-output`, domains that resolve in DNS are also written to that file, one per line (see "Test candidates first, then add" above).

`requirements.txt` has no hard dependencies; WHOIS needs the optional `python-whois` package (see the commented line there). Results are streamed to `test_inactivity_log.txt` (git-ignored). Exit code `0` means the run completed; `2` means the domain list was missing or invalid.

## Report issues

Report any issue on the [issue tracker](https://github.com/chihafuyu/CHF-Ad-Block/issues) or join the [discussions](https://github.com/chihafuyu/CHF-Ad-Block/discussions).

## Credits

Some domains in `CHF-Ad-Block.txt` were collected from public sources and passed through the candidate test in this repository before being added:

- **Windows telemetry:** domains from the MDL Windows 10 Telemetry Repository by Yen, fLOW, windooooooooows, and s1ave77 @ MDL — [forums.mydigitallife.net](https://forums.mydigitallife.net/threads/repo-windows-10-telemetry-repository.63874/)
- **uTorrent:** ad endpoints observed in dnscrypt-proxy logs — [DNSCrypt/dnscrypt-proxy](https://github.com/DNSCrypt/dnscrypt-proxy)
- **Internet Download Manager:** hostname blocklist sources — [source 1](https://nsaneforums.com/topic/222515-compilation-of-tutorials-guides-tips-updates/), [source 2](https://nsaneforums.com/topic/371047-discussion-internet-download-manager-fixes/)
- **Header format:** the subscription header style follows [HaGeZi's DNS blocklists](https://github.com/hagezi/dns-blocklists).
- The remaining domains were collected from the maintainer's AdGuard Home DNS logs and on-device testing.

## Disclaimer

Only filters for apps the maintainer has used are included. Feel free to improve this filter — pull requests are welcome.

Licensed under the [MIT License](LICENSE).
