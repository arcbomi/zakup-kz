"""KeePassXC and Kalkan sign-in for the Goszakup (zakup.gov.kz) Playwright session."""

import getpass
import json
import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

from zakup_core.errors import (
    AuthRequiredError,
    BrowserUnavailableError,
    CliUsageError,
    NcalayerUnavailableError,
    PortalParseError,
)

CHALLENGE = """
async page => {
    await page.goto("https://zakup.gov.kz/sso", {waitUntil: "domcontentloaded"});
    const choose = page.getByRole("button", {name: /Выбрать ЭЦП/});
    await choose.waitFor({timeout: 12000});
    await page.evaluate(() => {
        const NativeWebSocket = window.WebSocket;
        window.WebSocket = class extends NativeWebSocket {
            constructor(url, ...args) {
                const address = new URL(url);
                if (address.href !== "wss://127.0.0.1:13579/") {
                    super(url, ...args);
                    return;
                }
                const socket = new EventTarget();
                const dispatch = event => {
                    socket.dispatchEvent(event);
                    socket["on" + event.type]?.(event);
                };
                socket.readyState = NativeWebSocket.OPEN;
                socket.close = () => {};
                socket.send = raw => {
                    const message = JSON.parse(raw);
                    if (message.module === "kz.gov.pki.knca.commonUtils" &&
                        message.method === "signXml") {
                        window.zakupChallenge = message.args?.[2];
                        window.zakupFinish = signed => dispatch(new MessageEvent("message", {
                            data: JSON.stringify({code: "200", responseObject: signed})
                        }));
                    }
                };
                setTimeout(() => {
                    dispatch(new Event("open"));
                    dispatch(new MessageEvent("message", {
                        data: JSON.stringify({result: {version: "1.4"}})
                    }));
                }, 50);
                return socket;
            }
        };
    });
    await choose.click();
    const challenge = await page.waitForFunction(() => window.zakupChallenge, null, {timeout: 10000});
    return await challenge.jsonValue();
}
"""

COMPLETE = """
async (page, {signed, password, accountType}) => {
    if (new URL(page.url()).origin !== "https://zakup.gov.kz")
        throw Error("Unexpected sign-in page");
    await page.evaluate(signed => {
        window.zakupFinish(signed);
        delete window.zakupChallenge;
        delete window.zakupFinish;
    }, signed);
    await page.locator('input[type="radio"][value="' + accountType + '"]').click({timeout: 12000});
    const warning = page.locator('input[type="checkbox"]').first();
    if (!await warning.isChecked()) {
        await warning.click();
        await page.getByRole("button", {name: "Ознакомлен", exact: true}).click();
    }
    await page.locator('input[name="password"]').fill(password);
    await page.getByRole("button", {name: "Войти", exact: true}).click();
    await page.waitForURL(url => url.origin === "https://zakup.gov.kz" && url.pathname === "/home",
                         {timeout: 15000});
    return true;
}
"""


def run(command, *, failure, error_cls=AuthRequiredError, timeout=35, **kwargs):
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, check=True, timeout=timeout, **kwargs,
        )
    except FileNotFoundError:
        cls = BrowserUnavailableError if command[0] == "playwright-cli" else error_cls
        raise cls(f"Missing executable: {command[0]}", platform="goszakup") from None
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise error_cls(failure, platform="goszakup") from None
    return result.stdout


def credential(database, keyfile, entry):
    value = run(
        ["keepassxc-cli", "show", "--no-password", "-k", str(keyfile), "-s",
         "-a", "Password", str(database), entry],
        failure=f"Could not read the KeePassXC entry {entry}.",
        error_cls=AuthRequiredError,
    ).removesuffix("\n")
    if not value:
        raise AuthRequiredError(f"The KeePassXC entry {entry} is empty.", platform="goszakup")
    return value


def browser_code(session, code, failure):
    with os.fdopen(os.memfd_create("zakup-browser-code"), "w+") as source:
        source.write(code)
        source.flush()
        source.seek(0)
        path = f"/proc/{os.getpid()}/fd/{source.fileno()}"
        raw = run(
            ["playwright-cli", f"-s={session}", "--raw", "run-code", "--filename", path],
            failure=failure,
            error_cls=BrowserUnavailableError,
            timeout=45,
        )
    try:
        return json.loads(raw)
    except ValueError:
        raise PortalParseError(failure, platform="goszakup") from None


def login(args):
    if args.p12 is None:
        raise CliUsageError("Missing --p12 certificate path. Pass --p12 PATH.", platform="goszakup")
    if not args.p12.is_file():
        raise AuthRequiredError(
            f"Certificate is unreadable: {args.p12}. Set a valid path with --p12.",
            platform="goszakup",
        )
    database = Path.home() / "Documents/Passwords.kdbx"
    if not database.is_file():
        raise AuthRequiredError("KeePassXC database is unreadable.", platform="goszakup")
    user = getpass.getuser()
    roots = [Path("/run/media") / user, Path("/media") / user]
    keyfile = next(
        (key for root in roots for key in root.glob("**/keepassxc.keyx") if key.is_file()),
        None,
    )
    if keyfile is None:
        raise AuthRequiredError("Connect the USB drive containing keepassxc.keyx.", platform="goszakup")

    sessions = json.loads(run(
        ["playwright-cli", "--json", "list"],
        failure="Could not list Playwright sessions.",
        error_cls=BrowserUnavailableError,
    ))
    if not any(item["name"] == args.session and item["status"] == "open"
               for item in sessions["browsers"]):
        run(
            ["playwright-cli", f"-s={args.session}", "open", "about:blank",
             "--browser=firefox", "--persistent"],
            failure="Could not start the Playwright Firefox session.",
            error_cls=BrowserUnavailableError,
        )

    challenge = browser_code(args.session, CHALLENGE, "Could not read the Zakup sign-in challenge.")
    try:
        xml = ET.fromstring(challenge)
    except (ET.ParseError, TypeError):
        raise PortalParseError("Zakup returned an invalid sign-in challenge.", platform="goszakup") from None
    if xml.tag != "auth-challenge" or xml.findtext("purpose") != "identify":
        raise PortalParseError("Zakup returned an unexpected sign-in challenge.", platform="goszakup")

    signer = Path(__file__).resolve().parents[4] / "egov-kz/scripts/sign_xml.sh"
    signed = run(
        [str(signer), str(args.p12)],
        input=challenge,
        env={**os.environ, "NCALAYER_PASS": credential(database, keyfile, args.certificate_entry)},
        failure="Could not sign the Zakup challenge. Check the certificate and its KeePassXC entry.",
        error_cls=NcalayerUnavailableError,
    ).strip()
    if not signed:
        raise NcalayerUnavailableError("Kalkan returned an empty signature.", platform="goszakup")
    inputs = json.dumps({
        "signed": signed,
        "password": credential(database, keyfile, args.portal_entry),
        "accountType": args.account_type,
    })
    if browser_code(
        args.session,
        f"async page => ({COMPLETE})(page, {inputs})",
        "Zakup sign-in did not reach the authenticated home page.",
    ) is not True:
        raise AuthRequiredError("Could not verify Zakup sign-in.", platform="goszakup")
    print(f"Zakup signed in (Playwright session: {args.session}).")
