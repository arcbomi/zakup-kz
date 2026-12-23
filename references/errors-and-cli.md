CLIs and typed error codes

Per-platform CLIs (symlinked in '~/.local/bin/'):
1. 'zakup-goszakup': standalone CLI for unified Goszakup ('zakup.gov.kz'). Subcommands: 'preflight', 'login', 'search', 'find', 'discover', 'prune', 'brief', 'inspect', 'results', 'status', 'benchmark', 'list', 'move', 'scan-docs'.
2. 'zakup-samruk': standalone CLI for Samruk-Kazyna ('zakup.sk.kz'). Subcommands: 'search', 'find', 'discover' (supports '--radar', '--status', '--details', '--announcement', '--match'), 'inspect' ('--lot' / '--announcement'), 'list', 'move', 'scan-docs'.
3. 'zakup-eurasiantech': standalone CLI for EurasianTech-Tender ('eurasiantech-tender.kz'). Subcommands: 'search', 'find', 'discover', 'brief' (supports '--tab active|archive|canceled'), 'list', 'move', 'scan-docs'.
4. 'zakup': thin platform-first router ('zakup goszakup|samruk|eurasiantech <cmd> ...'), cross-platform tools ('zakup keywords list|show|validate|learn', 'zakup scan-docs <path>'), and backward-compatible top-level commands with '--platform gov|samruk|eurasiantech'.
5. 'tenders': compatibility workspace wrapper that auto-detects 'goszakup', 'samruk', or 'eurasiantech' from '--workspace DIR' (or cwd) and delegates 'discover', 'inspect', 'list', 'move', and 'import'.

Common flags:
1. '--json': emit structured JSON output and structured JSON error objects on stderr.
2. '--workspace DIR': target a specific platform workspace or procurement root (auto-discovered from cwd if omitted).
3. '--keywords SET': load 'keywords/<SET>.yaml' (repeatable) for search terms, 'tech_doc_terms', and hard 'filters:'. Pass '--no-filters' to bypass YAML hard filters during 'find' or 'discover'.

Typed 'ZakupError' codes and exit codes:
Every CLI error inherits from 'ZakupError' ('scripts/zakup_core/errors.py'), prints '[CODE] (platform) message' plus optional 'Hint:' on stderr (or '{"error": true, "code": ..., "exit_code": ..., "message": ..., "platform": ..., "hint": ..., "details": ...}' with '--json'), and exits with a distinct code:
1. 'CLI_USAGE_ERROR' (exit 2): invalid arguments, flags, or unsupported platform option.
2. 'PARTIAL_SEARCH_FAILURE' (exit 2): some search queries succeeded while others failed; retry only the failed queries and never claim no tenders exist.
3. 'WORKSPACE_CONFIG_ERROR' (exit 10): missing workspace, invalid YAML, malformed 'selecting.md' frontmatter, or bad candidate record.
4. 'KEYWORD_SET_NOT_FOUND' (exit 11): requested 'keywords/<name>.yaml' (or legacy profile) does not exist.
5. 'INVALID_STATE_TRANSITION' (exit 12): disallowed workspace move (valid transitions: '1_selecting' -> '2_submitted'|'1_giveup', '1_giveup' -> '1_selecting', '2_submitted' -> '3_won'|'3_lost').
6. 'AUTH_REQUIRED' (exit 20): upstream returned HTTP 401/403 or login is required (e.g. EurasianTech attachments).
7. 'SESSION_EXPIRED' (exit 21): Playwright browser session redirected to '/sso' or returned 401; re-run 'zakup-goszakup login'.
8. 'NCALAYER_UNAVAILABLE' (exit 22): local NCALayer/signing daemon is unreachable.
9. 'NETWORK_TIMEOUT' (exit 30): HTTP or socket timeout; reuse IDs and retry later.
10. 'RATE_LIMITED' (exit 31): upstream returned HTTP 429; back off and lower concurrency.
11. 'NETWORK_ERROR' (exit 32): DNS, connection, or transport failure contacting upstream portal.
12. 'UPSTREAM_HTTP_ERROR' (exit 40): non-401/403/404/429 upstream HTTP failure (for example 500/502/503).
13. 'PORTAL_PARSE_ERROR' (exit 41): unexpected API payload or missing HTML grid on portal page.
14. 'BROWSER_UNAVAILABLE' (exit 42): 'playwright-cli' missing, browser session closed, or browser timeout.
15. 'NOT_FOUND' (exit 50): lot, announcement, tracked record, or scan target not found (HTTP 404 or missing path).
16. 'LOT_CLOSED' (exit 51): lot is no longer accepting bids.
17. 'DOWNLOAD_FAILED' (exit 60): attachment download failed after retries (30/60/90 s).
18. 'EXTRACT_FAILED' (exit 61): text extraction failed (missing 'pdftotext'/'antiword'/'olefile' or empty/corrupt file).
