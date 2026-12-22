EurasianTech-Tender (eurasiantech-tender.kz)

Commercial and corporate B2B procurement portal (TOO EurasianTech: energy, mining/metallurgy, industrial buyers).

CLI commands (public search needs no login or EDS):
1. 'zakup search --platform eurasiantech "реле"'
2. 'zakup find --platform eurasiantech "реле" --limit 10'
3. 'zakup find --platform eurasiantech "реле" "трансформатор" --strict --stream --limit 10'
4. 'zakup find --platform eurasiantech --tab archive "трансформатор" --limit 5'
5. 'zakup brief --platform eurasiantech <id|number|url>'

Options and behavior:
1. '--platform' aliases: 'eurasiantech', 'eurasiantech-tender', 'et'.
2. '--tab': 'active' ('/Home/Purchases', default), 'archive' ('/Home/Arhiv'), 'canceled' ('/Home/Canceled'). Passing '--tab' with '--platform gov' is rejected.
3. Omitting keywords on 'zakup find --platform eurasiantech' lists newest active procurements.
4. '--strict' filters by whole words in the announcement title (portal server search also matches hidden lot specs, so '--strict' removes title mismatches).
5. '--max-budget KZT', '--workspace DIR', '--new', '--per-keyword', '--stream' (JSONL), and exit code 2 (partial failure) match gov behavior.

Portal and API mechanics:
1. Server-rendered HTML (ASP.NET Core MVC): no public JSON/Swagger API exists. 'scripts/zakup_eurasiantech.py' parses '<div id="purchase_grid"><table>' from '/Home/Purchases', '/Home/Arhiv', and '/Home/Canceled', and raises an error if the grid is missing (for example login or error page).
2. Header rule: requests must send 'Accept: text/html'. Sending 'Accept: application/json' plus 'X-Requested-With: XMLHttpRequest' returns HTTP 400.
3. Amounts and dates: amounts are without VAT in KZT ('скрыто' on some archived auctions becomes null). Timestamps are Asia/Almaty (UTC+5).
4. Concurrency and retries: 'robots.txt' declares 'Crawl-delay: 5'; CLI caps concurrency at 3 workers and retries transient failures 3x (15/30/60 s timeouts with 2 s backoff).

Authentication, specs, and bid submission:
1. Auth-gated details: '/Purchase/Index/{id}', '/Auction/Index/{id}', '/Account/Purchase/PurchaseDocs?Id={id}', and '/Account/Purchase/PurchaseDocsFilesGet/{attachmentId}' redirect (302) to '/Identity/Account/Login?ReturnUrl=...'.
2. 'zakup brief --platform eurasiantech <id|number|url>' returns public summary plus 'auth_required: true', 'url', and 'login_url' ('--text', '--save', and '--announcement' are rejected because attachments require login).
3. Login methods (query KeePassXC at runtime for credentials):
   a. Email + Password via 'POST /Identity/Account/Login' (ASP.NET Identity + '__RequestVerificationToken').
   b. EPZ SSO via 'POST /Identity/Account/ExternalLogin?returnUrl=%2F' ('provider=EPZ') -> 'zakup.gov.kz' OAuth2/OIDC ('client_id=eaett').
4. NCALayer / EDS is not needed to view specs or documents; it is required via local NCALayer only when signing and publishing a bid ('Подписать и опубликовать').
5. Support: HelpDesk +7 (7172) 64-80-60, 'helpdesk@et-tech.kz'.
