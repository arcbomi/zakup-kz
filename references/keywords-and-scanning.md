Keyword sets, document scanning, and price benchmarks

Root 'keywords/*.yaml' schema:
Store reusable domain keyword sets in '<procurement_root>/keywords/<id>.yaml'. Each YAML file defines:
1. 'id' and 'name': unique identifier and human-readable label.
2. 'platforms': optional list of target platforms ('goszakup', 'samruk', 'eurasiantech').
3. 'tru_codes': exact 15-digit ЕНС ТРУ codes (format 'XXXXXX.XXX.XXXXXX').
4. 'search_terms': mapping with 'ru' (Russian queries) and 'kk' (Kazakh queries) lists.
5. 'tech_doc_terms': mapping with 'must_any' (required domain signals, +10 each), 'boost' (positive signals, +3 each), and 'exclude' (disqualifying terms, -20 each, marks 'disqualified: true').
6. 'filters': optional hard filters applied automatically during 'find' and 'discover' (bypass with '--no-filters'): 'min_budget' (KZT), 'max_budget' (KZT), 'methods' (substring allowlist on procurement method), 'regions' (substring allowlist on location), 'exclude_customers' (substring blocklist on buyer), and 'min_days_left' (minimum days remaining before deadline).
7. 'research_meta': optional metadata recording research date, source notes, or version.

Linking keyword sets to platform workspaces:
1. In '<platform>/1_selecting/selecting.md', start the file with YAML frontmatter ('---') listing 'keyword_sets: [set_a, set_b]' (plus optional fallback 'keywords:' or 'samruk_keywords:').
2. 'discover' and 'scan-docs' resolve linked 'keyword_sets' automatically from '1_selecting/selecting.md', or you can override with repeatable '--keywords <name>'.

Keyword CLI and agent research loop:
1. 'zakup keywords list [--workspace DIR] [--json]': list all 'keywords/*.yaml' sets (and any legacy 'profiles/*.txt').
2. 'zakup keywords show <name> [--workspace DIR] [--json]': inspect TRU codes, RU/KK search terms, tech_doc_terms, and filters.
3. 'zakup keywords validate [name] [--workspace DIR] [--json]': validate required fields and numeric filter types (exits 10 on invalid YAML/schema).
4. 'zakup keywords learn [--workspace DIR] [--json]': read-only feedback analyzer that scans '3_won/' (weight 2) and '1_selecting/' (weight 1) vs '1_giveup/' and '3_lost/' across platform workspaces to suggest missing ЕНС ТРУ codes, high-signal domain phrases, and recurring giveup/exclude terms.
5. Research loop: start from domain terms, run 'zakup keywords learn' after reviewing/pruning lots, verify candidate TRU codes on live/completed lots, update 'keywords/<id>.yaml', and run 'zakup keywords validate'.

Technical document scanning ('zakup scan-docs'):
1. Command: 'zakup scan-docs <lot_dir|docs_dir|file> [--keywords SET] [--workspace DIR] [--json]' (also available as '<platform-cli> scan-docs').
2. Scans extracted '.txt' files (and '.pdf'/'.docx'/'.doc' when no sibling '.txt' exists) against 'tech_doc_terms' and outputs 'verdict' ('strong_match', 'match', 'weak_match', 'no_match', or 'disqualified'), 'score', matched terms, and line snippets.
3. Scanned-PDF OCR fallback: if 'pdftotext' yields fewer than 40 non-whitespace characters (or a saved '.txt' is nearly empty with a sibling '.pdf'), 'scan-docs' automatically runs 'pdftoppm' + 'tesseract' using available 'rus'/'kaz'/'eng' packs (up to 30 pages). Missing OCR tools never crash; they record 'ocr_skipped: true' and a warning.
4. Key procurement indicator extraction: regex-extracts 'delivery_terms' (delivery/service period lines), 'warranty' (warranty period lines), and boolean flags with evidence lines for 'st_kz_or_local_cert' (CT-KZ/ST-KZ/local content), 'requires_labor_resources' (specialists/labor resources), and 'requires_material_resources' (equipment/material resources).

Historical price and competitor benchmark ('zakup-goszakup benchmark'):
1. Command: 'zakup-goszakup benchmark --tru <ENS_TRU> | --query <TEXT> [--limit N] [--json]'.
2. Queries completed Goszakup lots on unified 'zakup.gov.kz', fetches award winners, and reports sample size, planned vs winning amounts, average/median/min/max discount %, and top winning suppliers with win counts and average discount.
3. Use before pricing a bid to calibrate margin and antidumping risk against recent market clearing prices.
