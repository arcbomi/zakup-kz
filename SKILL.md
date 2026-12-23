---
name: zakup-kz
description: >-
  Kazakhstan procurement on zakup.gov.kz, zakup.sk.kz, and
  eurasiantech-tender.kz. Sign in with ЭЦП, search lots, manage keyword sets,
  scan specs with OCR, benchmark prices, submit bids, and verify awards.
---

Zakup / Kazakhstan Procurement

Platforms and CLIs (symlinked in '~/.local/bin/'):
1. 'zakup-goszakup': unified Goszakup ('zakup.gov.kz'; never use legacy portals). Login wrapper: [relogin.sh](scripts/platforms/goszakup/relogin.sh).
2. 'zakup-samruk': Samruk-Kazyna ('zakup.sk.kz'; state-company buyers via Playwright).
3. 'zakup-eurasiantech': EurasianTech-Tender ('eurasiantech-tender.kz'; corporate B2B).
4. 'zakup': thin router ('zakup goszakup|samruk|eurasiantech ...', cross-platform 'zakup keywords', 'zakup scan-docs', and legacy '--platform').
5. 'tenders': compatibility workspace wrapper auto-detecting platform from '--workspace DIR' or cwd.

Primary commands:
1. 'zakup-goszakup preflight [--session S] [--p12 P12]' and 'zakup-goszakup login --p12 P12 [--session S] [--account-type ENTREPRENEUR|INDIVIDUAL]': check signing daemons/USB keyfile and sign in via KeePassXC and Kalkan.
2. 'zakup-goszakup find|discover', 'zakup-samruk find|discover|inspect', 'zakup-eurasiantech find|discover|brief': search open lots via keywords, '--keywords SET', or '1_selecting/selecting.md'. Goszakup auto-prunes expired '1_selecting/' lots to '1_giveup/' unless '--no-prune'.
3. 'zakup-goszakup prune [--workspace DIR] [--dry-run] [--json]': move expired/closed/not-found lots from '1_selecting/' to '1_giveup/' and write 'giveup.md' inside each lot folder.
4. 'zakup-goszakup brief <lot> [--save DIR | --text spec|contract]', 'results <lot> [--cabinet] [--save-protocol DIR]', 'status <ann> <app>': docs, awards, and persisted bid status (omit '-1' suffix).
5. 'zakup-goszakup benchmark --tru <TRU> | --query <TEXT> [--limit N] [--json]': historical winning discounts and top competitors.
6. 'zakup keywords list|show|validate|learn [--workspace DIR] [--json]': manage root 'keywords/*.yaml' sets and mine TRU codes, phrases, and exclude terms from workspace history.
7. 'zakup scan-docs <path> [--keywords SET] [--workspace DIR] [--json]': score docs against 'tech_doc_terms' (with scanned-PDF OCR fallback) and extract delivery, warranty, ST-KZ, and labor/material indicators.
8. '<platform-cli> list [STATE] [--workspace DIR]' and 'move <ann> <lot> <state> --evidence "..."': track and transition lot folders.

Core workflow:
1. Validate/refine root 'keywords/*.yaml' ('zakup keywords list|validate|learn') linked via 'keyword_sets:' in '<platform>/1_selecting/selecting.md'.
2. Discover lots with 'zakup-goszakup', 'zakup-samruk', or 'zakup-eurasiantech'; check '1_giveup/' before recommending.
3. For active matches on ALL platforms (Goszakup, Samruk-Kazyna, EurasianTech-Tender), ALWAYS fetch and inspect the technical specification/docs and run 'zakup scan-docs' before reporting or judging relevance (never stop at title-only results or 'auth_required: true' on EurasianTech-Tender; sign in via EPZ SSO in 'playwright-cli -s=egov' to download and read the tech spec). For Goszakup briefs, run 'zakup-goszakup brief <lot> --save <dir>/docs', read the full spec and draft contract, and run 'zakup-goszakup benchmark' before delivering a bid-ready brief.
4. Check tariffs, security, eligibility, and tax debt freshness before committing.
5. For authorized gov bids, run 'preflight', encrypt price (CryptoSocket), sign (NCALayer), publish, verify via 'status', and check awards via 'results'.

Guardrails:
1. NEVER use legacy portals ('goszakup.gov.kz', 'v3bl.goszakup.gov.kz', 'old.goszakup.gov.kz', 'procurement.gov.kz') for search, browsing, cabinet navigation, or scraping; ALWAYS use unified 'zakup.gov.kz' ('v3bl.goszakup.gov.kz/files/download_file/...' is strictly the API-returned file CDN URL).
2. Numbered workspace layout and folder-only rule: '1_selecting/' (with 'selecting.md'), '1_giveup/', '2_submitted/', '3_won/', '3_lost/' plus root 'keywords/*.yaml'. Every lot MUST be a folder (never loose '<ann>.md' files); 'prune'/'move' writes 'giveup.md' inside the lot folder. Active valid lots move to '1_giveup/' only after explicit user decline. Update 'memory.md' and 'todo.md' on every verified change.
3. Auth and secrets: reuse 'playwright-cli -s=egov' (Firefox; no Chrome MCP) and verify supplier identity first. Query KeePassXC at runtime for portal/cert entries and '.p12' paths; never hardcode company names, workspace paths, or cert filenames, never log secrets, and never scan '/'.
4. Errors and recovery: all CLIs emit typed 'ZakupError' codes ('--json' for structured stderr). Exit 2 ('PARTIAL_SEARCH_FAILURE') means partial search: retry failed queries only and never claim no tenders. Never rank by title alone.
5. Self-healing CLI and skill: if you hit any portal, auth, parser, or CLI issue or manual gap (such as missing login/download automation or a broken HTML selector), immediately patch the relevant script under 'scripts/' and update 'SKILL.md'/'references/' in '<skill-dir>/' (following 'skill-optimizer'), verify/test the fix, and run a read-only audit before finishing.

References (read only what the current step needs):
1. [CLIs and error codes](references/errors-and-cli.md): per-platform CLIs, common flags, all typed 'ZakupError' codes and exit codes.
2. [Keywords, scanning, and benchmarks](references/keywords-and-scanning.md): 'keywords/*.yaml' schema, 'selecting.md' linking, 'keywords learn', 'scan-docs' OCR/indicators, 'benchmark'.
3. [Sign-in and SSO](references/sign-in.md): 'zakup-goszakup login', 'relogin.sh', KeePassXC runtime rules, manual ЭЦП WebSocket SSO, VPN/WARP notes.
4. [NCALayer and CryptoSocket](references/ncalayer-cryptosocket.md): headless 'NURSignBundle' install and Wine/Docker CryptoSocket setup.
5. [Gov search and workspaces](references/gov-search-and-workspaces.md): unified search URLs, numbered workspace folders, folder-only '1_giveup/' rules, timeout recovery.
6. [Tender brief and specs](references/brief-and-specs.md): brief checklist, 'general-files/' group matching, spec/contract extraction, OCR.
7. [Pre-bid review and awards](references/pre-bid-and-awards.md): paid service tariffs, eligibility/security, award verification, Order No. 687 timing.
8. [Bid submission](references/submission.md): tax debt and wallet caveats, CryptoSocket/NCALayer desktop batches, Step 5 publish checks.
9. [Samruk-Kazyna](references/samruk.md): 'zakup-samruk' discovery, RU+KZ keyword sets, radar, TRU/model '--match', retries.
10. [EurasianTech-Tender](references/eurasiantech.md): 'zakup-eurasiantech' CLI, HTML parsing, headers, auth-gated specs, login methods.
