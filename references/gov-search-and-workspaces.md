Government lot discovery and workspace conventions

Active government lots:
1. Run 'zakup-goszakup find' (or 'zakup-goszakup discover --workspace DIR' to save candidates into '1_selecting/'). Supports quoted keywords, '--keywords SET', '--workspace DIR', '--new', '--max-budget KZT', '--strict', '--per-keyword', '--stream', '--limit N', '--no-prune', '--no-filters', and '--json'. Runs 'prune' on '1_selecting/' at startup unless '--no-prune' is passed, applies YAML 'filters:' unless '--no-filters' is passed, excludes archived lots, and sorts Almaty and RFQ first. Use 'zakup-goszakup search "<query>"' as a fallback link.
2. Unified platform search (ONLY supported search portal; newest first across all 5 platforms with accurate live statuses — NEVER use 'goszakup.gov.kz', 'v3bl.goszakup.gov.kz', 'old.goszakup.gov.kz', or 'procurement.gov.kz' for search, browsing, or scraping):
   'https://zakup.gov.kz/home/lots?limit=20&q=<QUERY>&system_id__in=1__2__3__6__7'
3. Useful ЕНС ТРУ keywords for IT and website tenders: 'сайт' (broadest, catches development and maintenance), 'Работы по разработке/созданию сайтов' (new builds, usually ЗЦП with 2-business-day windows), and 'Услуги по технической поддержке сайтов' (maintenance, sometimes includes redesigns). See [keywords-and-scanning.md](keywords-and-scanning.md) for reusable 'keywords/*.yaml' sets.

Numbered workspace layout and folder-only rule:
1. Procurement workspaces are data-only directories (no scripts inside); use global 'zakup-goszakup', 'zakup-samruk', 'zakup-eurasiantech', 'zakup', or 'tenders' with '--workspace DIR' or from inside the workspace directory.
2. Standard numbered state folders per platform: '1_selecting/' (contains 'selecting.md' with YAML frontmatter linking 'keyword_sets: [...]'), '1_giveup/', '2_submitted/', '3_won/', and '3_lost/'. Shared keyword definitions live in '<procurement_root>/keywords/*.yaml'. Legacy unnumbered names ('selecting/', 'review/', 'giveup/', 'submitted/', 'won/', 'lost/') are still accepted as read/CLI aliases.
3. Folder-only rule: every tracked lot MUST be a folder (for example '1_selecting/<announcement>_<slug>/' or '<announcement>_<lot>/') containing 'lot.json', 'docs/', and notes — never create loose '<announcement>.md' files directly in '1_selecting/' or '1_giveup/'.
4. Valid state transitions via '<platform-cli> move <ann> <lot> <state> --evidence "..."': '1_selecting' -> '2_submitted' or '1_giveup'; '1_giveup' -> '1_selecting'; '2_submitted' -> '3_won' or '3_lost'. Invalid transitions exit 12 ('INVALID_STATE_TRANSITION'). Move submitted bids to '3_lost/' only after an award protocol confirms a non-win.
5. Keep downloaded specifications and contracts in '<lot_dir>/docs/', run 'zakup scan-docs <lot_dir>', and search extracted '.txt' files with 'rg -n -C 2'.
6. Update 'memory.md' (IDs, Almaty deadline, budget, verified terms/sources, pricing, security, status) and 'todo.md' (blockers and next actions) on every verified change.

Declined and auto-archived lots ('1_giveup/'):
1. Check '<workspace>/1_giveup/' against announcement and lot numbers before recommending any lot.
2. Auto-archive expired or invalid candidates: run 'zakup-goszakup prune [--workspace DIR] [--dry-run] [--json]' directly, or let 'zakup-goszakup find|discover' run it at startup (skip with '--no-prune'). Any lot folder in '1_selecting/' that is expired ('offer_end_date <= now') or closed/invalid/not found is moved automatically to '1_giveup/<folder>' and 'prune' writes or appends 'giveup.md' INSIDE that lot folder (never as a loose file in '1_giveup/').
3. Active valid lots require explicit user decline before moving to '1_giveup/' via 'move <ann> <lot> 1_giveup --evidence "<reason>"', which records 'history.jsonl' and writes 'giveup.md' inside the moved lot folder.

Timeouts and HTTP 503 recovery:
1. 'find' and 'discover' retry transient failures 3x (15/30/60 s). Exit code 2 ('PARTIAL_SEARCH_FAILURE') means partial search: retry only failed keywords and never claim no tenders exist.
2. On timeout ('NETWORK_TIMEOUT', exit 30) or HTTP 503 ('UPSTREAM_HTTP_ERROR', exit 40), reuse IDs from the first search, check status before retrying, and note blocked hosts in 'memory.md'. See [errors-and-cli.md](errors-and-cli.md) for all error codes.
