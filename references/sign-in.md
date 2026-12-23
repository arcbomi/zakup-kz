Zakup sign-in and ЭЦП SSO on Linux

Reuse the authenticated 'playwright-cli -s=egov' session when its supplier identity matches. Goszakup uses unified 'zakup.gov.kz' ONLY (NEVER use old portals such as 'goszakup.gov.kz', 'v3bl.goszakup.gov.kz', 'old.goszakup.gov.kz', or 'procurement.gov.kz'). Samruk-Kazyna uses 'zakup.sk.kz'. EurasianTech uses 'eurasiantech-tender.kz'.

CLI sign-in:
1. Run 'zakup-goszakup login' (or the wrapper 'scripts/platforms/goszakup/relogin.sh', which reads '$ZAKUP_P12' or '--p12' and delegates to 'zakup-goszakup login') when the session needs sign-in. Query KeePassXC at runtime to discover the matching certificate entry, portal entry, certificate '.p12' path, and account type, then pass '--p12', '--certificate-entry', '--portal-entry', and '--account-type' ('ENTREPRENEUR' or 'INDIVIDUAL') as needed (see 'zakup-goszakup login --help').
2. The command uses the active tab for SSO and verifies arrival at '/home'. To verify bid access, run 'zakup-goszakup status <announcement_id> <application_id>'.
3. The CLI passes the portal password and signed XML to Playwright through an anonymous Linux memory file and gives the signer its password through a short-lived environment variable. Use the manual steps below only for recovery.

Credentials via KeePassXC:
Always look up portal and certificate credentials in the user's KeePassXC database before sign-in or signing. Follow the KeePassXC skill's dynamic USB keyfile lookup and search for the matching portal or certificate entry. If the USB keyfile or matching entry is unavailable, ask the user to make it available.
1. Portal password: use 'keepassxc-cli clip' for the matching portal entry, then paste from clipboard into the focused password field. Never pass it in 'playwright-cli type' or shell arguments.
2. Headless XML signing: read the certificate password into a short-lived shell variable via 'keepassxc-cli show --no-password -k "$KEYFILE" -s -a Password "$DB" "<entry>"', export it as 'NCALAYER_PASS' only for the signing command, then immediately unset it. Never print it.
3. Native NCALayer dialogs: copy the matching certificate entry password via KeePassXC clipboard and paste into the password field. Let the user type it if clipboard paste is unavailable.
4. Never include secrets in tool output, logs, saved notes, API traces, or checkpoints.

Manual ЭЦП SSO recovery:
1. Open 'https://zakup.gov.kz/sso' in 'playwright-cli -s=egov' ('--browser=firefox --persistent'). Inject a 'window.WebSocket' shim for 'wss://127.0.0.1:13579/' that emits 'open' plus '{ result: { version: "1.4" } }', records 'send(raw)', and stores 'window.__wsInst'. Click 'Выбрать ЭЦП ключ'. The page sends a 'kz.gov.pki.knca.commonUtils' / 'signXml' JSON request whose 'args[2]' holds the one-time '<auth-challenge>' XML.
2. Sign 'args[2]' with egov-kz's headless signer:
   'printf "%s" "$XML" | ~/.gemini/config/skills-lazy/kz-edu/egov-kz/scripts/sign_xml.sh "<PATH_TO_P12>"'
   'unset NCALAYER_PASS'
   Emit '{ code: "200", responseObject: signedXml }' back into 'window.__wsInst' ('zakup.gov.kz' uses 'commonUtils.signXml' response format).
3. Select the account type radio ('input[type=radio][value=ENTREPRENEUR]' for ИП or 'INDIVIDUAL' for физлицо), click the warning checkbox ('input[type=checkbox]'), click 'Ознакомлен' in the modal to close it and check the box, enter the portal password in 'input[name=password]' via clipboard or in-memory input, and click 'Войти'.
4. Wait for redirect through '/sso/callback' to 'https://zakup.gov.kz/home'.

Network and signing notes:
1. If 'zakup.gov.kz' or its file CDN fails to load over VPN or Cloudflare WARP, check access from the usual Kazakhstan connection.
2. If signing prompts that the Goszakup NCALayer module is missing, install 'NURSignBundle' per [ncalayer-cryptosocket.md](ncalayer-cryptosocket.md).
