Samruk-Kazyna (zakup.sk.kz) and multi-workspace discovery

Use the official Samruk portal ('zakup.sk.kz') for state-company buyers (АЖК, КТЖ, QazaqGaz, KEGOC, ПНХЗ, and similar), even when 'zakup.gov.kz' indexes them.

Workspaces and 'zakup-samruk' CLI:
1. Procurement workspaces are data-only directories holding '1_selecting/selecting.md' (linking root 'keywords/*.yaml' sets via 'keyword_sets: [...]'), and numbered state folders '1_selecting/', '1_giveup/', '2_submitted/', '3_won/', and '3_lost/' (folder-only rule: every lot is a folder; never loose '<ann>.md' files).
2. Primary CLI: 'zakup-samruk' (or 'zakup samruk ...'; compatibility wrapper 'tenders' also auto-detects Samruk from '--workspace DIR' or cwd).
3. Core commands:
   'zakup-samruk find [keywords...] [--keywords SET] [--limit N] [--jobs 1..3] [--match STR] [--no-filters]'
   'zakup-samruk discover [--workspace DIR] [--keyword K | --keywords SET] [--limit N] [--match STR]'
   'zakup-samruk list [STATE] [--workspace DIR]'
   'zakup-samruk move <ann> <lot> <state> --evidence "..." [--workspace DIR]'
   'zakup-samruk scan-docs <path> [--keywords SET] [--workspace DIR]'
4. For a broad multi-portal search, run 'zakup-goszakup find "<kw>" --strict', 'zakup-eurasiantech find "<kw>" --strict', and 'zakup-samruk discover --workspace <samruk_dir> --keyword "<kw>"'.

Keywords and RU+KZ sets:
'zakup.sk.kz' uses both Russian and Kazakh titles (for example 'релелік қорғау', 'қорғау құрылғысы', 'модульдік ғимарат'), so always include both 'ru' and 'kk' terms in root 'keywords/*.yaml' sets.
1. Link relevant sets in '1_selecting/selecting.md' ('keyword_sets: [...]') or pass '--keywords <name>' (legacy '--profile <name>' is also supported).
2. Run gov and Samruk workspaces in parallel when checking the same keyword set.

Radar, early announcements, and known IDs:
1. 'zakup-samruk discover --radar --keywords <SET>' lists announcements in all statuses (including 'DISCUSSION_PUBLISHED' / 'Алдын ала талқылау' and closed history) without writing to '1_selecting/'. Regular 'discover' searches only 'PUBLISHED'.
2. Preliminary discussions: 'zakup-samruk discover --radar --status DISCUSSION_PUBLISHED --keywords <SET> --limit 5'.
3. Portal status filters: 'DISCUSSION_PUBLISHED', 'DISCUSSION_CLOSED', 'PURCHASING_APPROVE'. Card status codes can differ (for example 'UNDER_CONSIDERATION_APPROVER' maps to approval). Verify start and end dates separately; '--details' fetches buyer and discussion deadline (use with small '--limit').
4. Known IDs: check user-supplied numbers or URLs directly regardless of search index via 'zakup-samruk discover --radar --announcement <ID>'. Status filters like 'DISCUSSION_CLOSED' or 'PURCHASING_APPROVE' can return empty even when cards exist; verify with ALL radar and direct IDs.
5. Explicit keywords and '--keywords' sets search lots without 'w=true' ('w=true' restricts to WORKS and hides GOODS).

Technical specs, TRU codes, and lot inspection:
1. Portal search may not index model names in technical attributes. Search a broad indexed title, then post-filter cards with repeatable '--match' (OR semantics; TRU codes match whole, models match token sequence):
   'zakup-samruk discover --keyword "реле защиты" --match "BF-80/Q" --match "271224.300.000003"'
2. Inspect individual lots or announcements (read-only JSONL, does not write '1_selecting/'):
   'zakup-samruk inspect --lot <LOT_ID>'
   'zakup-samruk inspect --announcement <ANN_ID> --match "<TRU_OR_MODEL>"'
3. Report target lot sums separately from total announcement sums; a document list does not mean PDFs were read.

Reliability, retries, and CLI internals:
1. Modules under 'scripts/platforms/samruk/': 'cli.py' (CLI commands), 'search.py' (queue/retries), 'browser.py' (Firefox sessions/timeouts), 'samruk-browser.js' (navigation/interception/filtering/pagination), 'records.py' (record mapping).
2. Uses up to 2 Firefox sessions by default ('--jobs 1|2|3'). Runs all first attempts before retrying failed queries (25/40/60 s header waits, 20 s body cap, 55/80/120 s query deadline). Partial matches and checked IDs survive retries; broken sessions recreate individually; never close a tab before awaiting body read.
3. Streams results as queries complete; stderr shows progress and failed queries. Exit 2 ('PARTIAL_SEARCH_FAILURE') means partial search (retry only failed keywords, never claim no tenders); exit 42 ('BROWSER_UNAVAILABLE') indicates Playwright/browser failure. Public search needs no EDS.
