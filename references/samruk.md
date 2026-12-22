Samruk-Kazyna (zakup.sk.kz) and multi-workspace discovery

Use the official Samruk portal ('zakup.sk.kz') for state-company buyers (АЖК, КТЖ, QazaqGaz, KEGOC, ПНХЗ, and similar), even when 'zakup.gov.kz' indexes them.

Workspaces and global 'tenders' CLI:
1. Procurement workspaces are data-only directories holding rules in 'selecting.md' (or 'selecting rule.md'), optional keyword profiles in 'profiles/NAME.txt', and state folders 'review/', 'selecting/', 'submitted/', 'won/', 'lost/', 'giveup/'.
2. The global 'tenders' CLI lives in this skill ('scripts/tenders', symlinked at '~/.local/bin/tenders'). It operates on '--workspace DIR' or 'Path.cwd()', auto-detects 'goszakup' vs 'samruk' from the workspace folder name (override with '--platform goszakup|samruk'), locates 'samruk-search.py' in 'scripts/', and resolves profiles from '<workspace>/profiles' or '<workspace>/../goszakup/profiles'.
3. Core commands: 'tenders [--workspace DIR] discover [--keyword K | --profile NAME] [--limit N]', 'tenders [--workspace DIR] list [STATE]', 'tenders [--workspace DIR] move <ann> <lot> <state> --evidence ...'.
4. For a broad multi-portal search, run 'zakup find "<kw>" --strict', 'zakup find --platform eurasiantech "<kw>" --strict', and 'tenders --workspace <samruk_dir> discover --keyword "<kw>"' (or 'zakup find --platform samruk "<kw>"').

Keywords and RU+KZ profiles:
'zakup.sk.kz' uses both Russian and Kazakh titles (for example 'релелік қорғау', 'қорғау құрылғысы', 'модульдік ғимарат'), so always search RU + KZ.
1. Start with a fast profile (for example '--profile relay-protection-fast', 13 priority RU/KZ phrases) and expand to full profiles in 'profiles/NAME.txt' (one phrase per line) when broader coverage is needed.
2. Run gov and Samruk workspaces in parallel when checking the same profile.

Radar, early announcements, and known IDs:
1. 'tenders discover --radar --profile <NAME>' lists announcements in all statuses (including 'DISCUSSION_PUBLISHED' / 'Алдын ала талқылау' and closed history) without writing to 'review/'. Regular 'discover' searches only 'PUBLISHED'.
2. Preliminary discussions: 'tenders discover --radar --status DISCUSSION_PUBLISHED --profile <NAME> --limit 5'.
3. Portal status filters: 'DISCUSSION_PUBLISHED', 'DISCUSSION_CLOSED', 'PURCHASING_APPROVE'. Card status codes can differ (for example 'UNDER_CONSIDERATION_APPROVER' maps to approval). Verify start and end dates separately; '--details' fetches buyer and discussion deadline (use with small '--limit').
4. Known IDs: check user-supplied numbers or URLs directly regardless of search index via 'tenders discover --radar --announcement <ID>'. Status filters like 'DISCUSSION_CLOSED' or 'PURCHASING_APPROVE' can return empty even when cards exist; verify with ALL radar and direct IDs.
5. Explicit keywords and profiles search lots without 'w=true' ('w=true' restricts to WORKS and hides GOODS).

Technical specs, TRU codes, and lot inspection:
1. Portal search may not index model names in technical attributes. Search a broad indexed title, then post-filter cards with repeatable '--match' (OR semantics; TRU codes match whole, models match token sequence):
   'tenders discover --keyword "реле защиты" --match "BF-80/Q" --match "271224.300.000003"'
2. Inspect individual lots or announcements (read-only JSONL, does not write 'review/'):
   'tenders inspect --lot <LOT_ID>'
   'tenders inspect --announcement <ANN_ID> --match "<TRU_OR_MODEL>"'
3. Report target lot sums separately from total announcement sums; a document list does not mean PDFs were read.

Reliability, retries, and CLI internals:
1. Skill modules under 'scripts/': 'tenders' (workspace tracker), 'samruk-search.py' (queue/retries), 'samruk_browser.py' (Firefox sessions/timeouts), 'samruk-browser.js' (navigation/interception/filtering/pagination), 'samruk_records.py' (record mapping).
2. Uses up to 2 Firefox sessions by default ('--jobs 1|2|3'). Runs all first attempts before retrying failed queries (25/40/60 s header waits, 20 s body cap, 55/80/120 s query deadline). Partial matches and checked IDs survive retries; broken sessions recreate individually; never close a tab before awaiting body read.
3. Streams results as queries complete; stderr shows progress and failed queries. Exit 2 means partial search (retry only failed keywords, never claim no tenders); exit 1 means total failure. Public search needs no EDS.
