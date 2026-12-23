Tender brief and technical specification extraction

Tender brief checklist:
Treat 'find a zakup' and similar requests as a bid-ready assessment. Read the full technical specification and draft contract for the strongest lead before answering, and explicitly state what remains unverified.
1. Run 'zakup-goszakup brief <lot> [--announcement <number>] --save <dir>/docs' (or '--text spec' / '--text contract'). Follow with 'zakup scan-docs <dir> [--workspace DIR]' to score 'tech_doc_terms' and extract key procurement indicators (delivery terms, warranty, ST-KZ/local content, labor/material resource requirements). Pipe text to 'rg' for targeted clause checks. DOCX extraction uses Python; PDF requires 'pdftotext'; legacy binary '.doc' uses 'antiword', 'catdoc', or 'olefile'.
2. Lead with buyer, announcement and lot numbers, budget, procurement method, live status, exact Almaty deadline, and links to the official announcement, specification, and draft contract.
3. Summarize deliverables, service period, location, remote or onsite terms, platform and dependencies, SLA response and resolution times, weekend coverage, and work limits.
4. Identify who pays for hosting, domains, licenses, and other direct costs, plus eligibility, required evidence, vendor restrictions, ST-KZ/local certificates, labor/material resources, and bid and performance security.
5. Explain acceptance procedure, payment timing and frequency (distinguish payment deadline after acceptance from payment schedule), advance terms, penalties, fit assessment, price benchmark ('zakup-goszakup benchmark'), and unresolved facts that materially affect decision or price.

Technical specifications and contract drafts:
1. Titles can lie: always read the full technical specification before ranking or recommending a lot.
2. Use unified 'zakup.gov.kz' ONLY. 'zakup-goszakup brief' reads 'zakup.gov.kz/api/core/api/public/announcements/<id>/general-files/' and downloads from the direct file CDN URLs returned by that API ('v3bl.goszakup.gov.kz/files/download_file/...'). NEVER use old portals ('goszakup.gov.kz', 'v3bl.goszakup.gov.kz', 'old.goszakup.gov.kz', 'procurement.gov.kz') for search, browsing, cabinet navigation, or scraping.
3. Document group matching on 'zakup.gov.kz/api/core/api/public/announcements/<id>/general-files/': groups are classified primarily by normalized Russian/Kazakh group name ('техническая спецификация' / 'техникалық ерекшелік' -> spec, 'проект договора' / 'шарт жобасы' -> contract, 'обеспечение заявки' / 'өтінімді қамтамасыз ету' -> bid-security flag), with group IDs ('1006'/'1043' contract, '1007'/'1008'/'1015'/'1044' spec, '1634' bid-security) as fallback. Check raw 'general-files/' JSON if an expected document is missing.
4. The file host is slow (~20 s per '.doc'). 'zakup-goszakup brief' retries at 30/60/90 s, saves non-PDF/DOC/DOCX attachments ('.xlsx', '.zip', '.png', '.rtf') without crashing, and records per-file 'error' or 'extract_error'; rerun sequentially if a download fails.
5. Scanned PDFs: 'zakup scan-docs' automatically detects scanned PDFs (<40 non-whitespace chars from 'pdftotext') and falls back to 'pdftoppm' + 'tesseract' ('rus+kaz+eng', up to 30 pages). If OCR tools are missing, it reports 'ocr_skipped: true' so you can render pages as images before summarizing.

Manual document fallback (when CLI download fails or omits a file):
1. Unified UI ('zakup.gov.kz'): follow the announcement link, open 'Документация', click 'Перейти' on the 'Техническая спецификация' or 'Проект договора' row, then download in the dialog.
