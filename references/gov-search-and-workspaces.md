Government lot discovery and workspace conventions

Active government lots:
1. Run 'zakup find' first (optionally with quoted keywords, '--workspace DIR', '--new', '--max-budget KZT', '--strict', '--per-keyword', '--stream', '--limit N', '--no-prune'). It runs 'zakup prune' on '<workspace>/selecting/' at startup (unless '--no-prune' is passed), searches open government lots, adds website matches filed under general information-system support by default, excludes archived lots, and sorts Almaty and RFQ first. Use 'zakup search "<query>"' as a fallback link.
2. Unified platform search (ONLY supported search portal; newest first across all 5 platforms with accurate live statuses — NEVER use 'goszakup.gov.kz', 'v3bl.goszakup.gov.kz', 'old.goszakup.gov.kz', or 'procurement.gov.kz' for search, browsing, or scraping):
   'https://zakup.gov.kz/home/lots?limit=20&q=<QUERY>&system_id__in=1__2__3__6__7'
3. Useful ЕНС ТРУ keywords for IT and website tenders: 'сайт' (broadest, catches development and maintenance), 'Работы по разработке/созданию сайтов' (new builds, usually ЗЦП with 2-business-day windows), and 'Услуги по технической поддержке сайтов' (maintenance, sometimes includes redesigns).

Workspace and folder conventions:
1. Procurement workspaces are data-only directories (no scripts inside); use global 'zakup' and 'tenders' CLIs with '--workspace DIR' or from inside the workspace directory.
2. Read the active workspace's 'selecting.md' or 'selecting rule.md' for current tariff limits, budget ceilings, and search rules.
3. Put shortlisted candidates under '<workspace>/selecting/<announcement>_<slug>/' (include lot number if multiple) and authorized or active bids directly under '<workspace>/<announcement>_<slug>/' so 'zakup find --new' tracks them. Move bids to '<workspace>/lost/<announcement>_<slug>/' only after an award protocol confirms a non-win.
4. Keep downloaded specifications and contracts in '<lot_dir>/docs/' and search extracted '.txt' files with 'rg -n -C 2' (inspect surrounding clauses if ambiguous).
5. You MUST update 'memory.md' (IDs, Almaty deadline, budget, verified terms/sources, pricing, security, status) and 'todo.md' (blockers and next actions) on every verified change.

Declined and auto-archived lots ('giveup/'):
1. Check '<workspace>/giveup/' against announcement and lot numbers before recommending any lot. 'zakup find' skips both 'giveup/*.md' and 'giveup/*/'.
2. Auto-archive expired or invalid candidates: run 'zakup prune [--workspace DIR] [--dry-run] [--json]' directly, or let 'zakup find' run it automatically at startup (skip with '--no-prune'). Any lot in 'selecting/' that is expired ('offer_end_date <= now') or invalid, closed, or not found is moved automatically to 'giveup/<dir>'. On auto-move, 'zakup prune' creates 'giveup/<announcement>.md' with the reason, timestamp, and metadata (or appends to 'history.jsonl' in 'tenders'-style workspaces).
3. Active valid lots still require explicit user decline before moving to 'giveup/'. For user-declined lots, keep one Markdown file per announcement/lot in 'giveup/' recording decline date, IDs, official link, budget, deadline with timezone, useful findings, and links to any saved tender files; attribute reasons to the user only if stated.

Timeouts and HTTP 503 recovery:
1. 'zakup find' retries transient failures 3x (15/30/60 s). Exit code 2 means partial search: retry only failed keywords and never claim no tenders exist.
2. On timeout or HTTP 503, reuse IDs from the first search, check status before retrying, and note blocked hosts in 'memory.md'.
