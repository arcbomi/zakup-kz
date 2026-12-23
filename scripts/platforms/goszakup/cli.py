"""Standalone CLI and document/cabinet helpers for Goszakup (zakup.gov.kz)."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import getpass
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen
from xml.etree import ElementTree
from zipfile import BadZipFile

from platforms.goszakup.login import login
from platforms.goszakup.public import (
    ORIGIN,
    benchmark_lots,
    find_lots,
    format_benchmark_report,
    lot_summary,
    procurement_workspace,
    prune_selecting,
    public_json,
    resolve_lot,
)
from zakup_core.errors import (
    BrowserUnavailableError,
    CliUsageError,
    DownloadFailedError,
    ExtractFailedError,
    NotFoundError,
    PortalParseError,
    SessionExpiredError,
    WorkspaceConfigError,
    ZakupArgumentParser,
    ZakupError,
    classify_network_error,
    handle_cli_error,
)
from zakup_core.keywords import (
    detect_extension,
    extract_text,
    format_scan_docs_report,
    legacy_doc_text,
    resolve_workspace_keywords,
    scan_docs,
)
from zakup_core.workspace import (
    STATE_CHOICES,
    list_records,
    move_record,
    resolve_workspace,
    save_candidates,
)

# Fallback document group IDs when group names are absent/unrecognized:
# 1006/1043: contract (ЗЦП/ОИ); 1007/1008/1015/1044: spec (ЗЦП/ОИ/other methods).
DOC_GROUPS = {
    1006: "contract",
    1007: "spec",
    1008: "spec",
    1015: "spec",
    1043: "contract",
    1044: "spec",
}
SPEC_GROUP_NAMES = ("техническая спецификация", "техникалық ерекшелік")
CONTRACT_GROUP_NAMES = ("проект договора", "шарт жобасы")
BID_SECURITY_GROUP_NAMES = ("обеспечение заявки", "өтінімді қамтамасыз ету")

STATUS_CODE = """
async page => {
    const check = await page.context().newPage();
    try {
        const application = check.waitForResponse(response => {
            const url = new URL(response.url());
            return url.origin === target.origin &&
                url.pathname === "/api/v1/applications/" + applicationId &&
                response.request().method() === "GET";
        }, {timeout: 25000}).catch(() => null);
        const login = check.waitForURL(url =>
            url.origin === target.origin && url.pathname.startsWith("/sso"),
            {timeout: 25000}
        ).then(() => null, () => null);
        await check.goto(target.href, {waitUntil: "commit", timeout: 25000}).catch(() => null);
        const response = await Promise.race([application, login]);
        if (!response) {
            const redirected = new URL(check.url()).pathname.startsWith("/sso");
            return {error: redirected ? "Sign in to Zakup in this browser session." :
                "The portal did not return an application status.", session_expired: redirected};
        }
        if (response.status() === 401)
            return {error: "Sign in to Zakup in this browser session.", session_expired: true};
        if (!response.ok())
            return {error: "Application read returned HTTP " + response.status() + "."};

        const data = await response.json();
        if (String(data.application_id) !== applicationId ||
            String(data.announcement_id) !== announcementId ||
            typeof data.status !== "string" || !data.status)
            return {error: "The portal response did not verify the requested application."};

        return {
            announcement_id: data.announcement_id,
            application_id: data.application_id,
            status: data.status,
            status_code: data.status_code,
            status_name: data.status_name,
            actions: data.actions || null
        };
    } finally {
        await check.close();
    }
}
"""

CABINET_RESULTS_CODE = """
async page => {
    const tab = await page.context().newPage();
    try {
        await tab.goto(targetUrl, {waitUntil: "domcontentloaded", timeout: 25000});
        if (new URL(tab.url()).pathname.startsWith("/sso")) {
            return {error: "Sign in to Zakup in this browser session.", session_expired: true};
        }
        await tab.getByRole("tab", {name: "Протоколы"}).waitFor({timeout: 15000});
        await tab.getByRole("tab", {name: "Протоколы"}).click();
        await tab.waitForTimeout(1800);
        const protocols = await tab.locator("tbody tr").allInnerTexts();
        let savedPdf = null;
        if (saveDir) {
            const dlBtn = tab.locator('button[aria-label="Скачать"]').first();
            if (await dlBtn.count() > 0) {
                const [download] = await Promise.all([
                    tab.waitForEvent("download", {timeout: 20000}),
                    dlBtn.click()
                ]);
                const rawName = download.suggestedFilename() || "protocol.pdf";
                const fname = rawName.split(/[\\/]/).pop() || "protocol.pdf";
                savedPdf = saveDir + "/" + (fname.startsWith("protocol_") ? fname : "protocol_" + fname);
                await download.saveAs(savedPdf);
            }
        }
        await tab.getByRole("tab", {name: "Информация о победителях"}).click();
        await tab.waitForTimeout(1800);
        const winners = await tab.locator("tbody tr").allInnerTexts();
        return {protocols, winners, saved_pdf: savedPdf};
    } finally {
        await tab.close();
    }
}
"""


def numeric_id(value):
    if not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise argparse.ArgumentTypeError("use the numeric portal ID")
    return str(value)


def session_name(value):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        raise argparse.ArgumentTypeError("invalid Playwright session name")
    return value


def positive_limit(value):
    if not value.isascii() or not value.isdigit() or len(value) > 3 or not 1 <= int(value) <= 100:
        raise argparse.ArgumentTypeError("expected a value from 1 to 100")
    return int(value)


def tcp_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def preflight(args):
    user = getpass.getuser()
    roots = [Path("/run/media") / user, Path("/media") / user]
    keyfile = next(
        (key for root in roots for key in root.glob("**/keepassxc.keyx") if key.is_file()),
        None,
    )
    session_open = False
    try:
        raw = subprocess.run(
            ["playwright-cli", "--json", "list"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
        sessions = json.loads(raw)
        session_open = any(
            item["name"] == args.session and item["status"] == "open"
            for item in sessions.get("browsers", [])
        )
    except (FileNotFoundError, subprocess.SubprocessError, ValueError):
        session_open = False

    report = {
        "platform": "goszakup",
        "session": args.session,
        "playwright_session_open": session_open,
        "cryptosocket_ws": tcp_open("127.0.0.1", 6126),
        "cryptosocket_wss": tcp_open("127.0.0.1", 6127),
        "ncalayer": tcp_open("127.0.0.1", 13579),
        "p12_exists": args.p12.is_file() if args.p12 is not None else None,
        "keepass_db_exists": (Path.home() / "Documents/Passwords.kdbx").is_file(),
        "keepass_keyfile": str(keyfile) if keyfile else None,
    }
    print(json.dumps(report, ensure_ascii=False))


def application_status(args):
    url = (
        f"{ORIGIN}/cabinet/purchase/announcements/{args.announcement}/apply"
        f"?step=5&id={args.application}"
    )
    code = (
        "async page => {"
        f"const target = new URL({json.dumps(url)});"
        f"const announcementId = {json.dumps(args.announcement)};"
        f"const applicationId = {json.dumps(args.application)};"
        f"return ({STATUS_CODE})(page);"
        "}"
    )
    try:
        run = subprocess.run(
            ["playwright-cli", f"-s={args.session}", "--raw", "run-code", code],
            capture_output=True, text=True, timeout=45, check=True,
        )
        result = json.loads(run.stdout)
    except FileNotFoundError as exc:
        raise BrowserUnavailableError("playwright-cli is required.", platform="goszakup") from exc
    except subprocess.TimeoutExpired as exc:
        raise BrowserUnavailableError("Timed out while checking Zakup.", platform="goszakup") from exc
    except (subprocess.CalledProcessError, ValueError) as exc:
        raise BrowserUnavailableError(
            "Unable to read Zakup. Check that the Playwright session is open.",
            platform="goszakup",
        ) from exc
    if not isinstance(result, dict):
        raise PortalParseError("Unexpected portal response.", platform="goszakup")
    if "error" in result:
        if result.get("session_expired"):
            raise SessionExpiredError(result["error"], platform="goszakup", hint="Run `zakup-goszakup login`.")
        raise PortalParseError(result["error"], platform="goszakup")
    print(json.dumps(result, ensure_ascii=False))


def unified_documents(lot):
    announcement = numeric_id(str(lot["announcement_id"]))
    documents = {"spec": [], "contract": []}
    try:
        groups = public_json(f"announcements/{announcement}/general-files/")
    except NotFoundError:
        return documents, None
    except HTTPError as error:
        if error.code == 404 or error.code >= 500:
            return documents, None
        raise
    bid_security_required = None
    for group in groups:
        group_meta = group.get("group") or {}
        group_id = group_meta.get("id")
        names = " ".join(
            " ".join(str(group_meta.get(key) or "").split())
            for key in ("name", "name_ru", "name_kk")
        ).casefold()
        if group_id == 1634 or any(label in names for label in BID_SECURITY_GROUP_NAMES):
            bid_security_required = group.get("is_require_suppliers")
        if any(label in names for label in SPEC_GROUP_NAMES):
            kind = "spec"
        elif any(label in names for label in CONTRACT_GROUP_NAMES):
            kind = "contract"
        else:
            kind = DOC_GROUPS.get(group_id)
        if kind is None:
            continue
        for entry in group.get("files") or []:
            linked_lot = entry.get("lot")
            file = entry.get("file")
            if file and (linked_lot is None or str(linked_lot["id"]) == str(lot["id"])):
                documents[kind].append({"name": file["filename"], "url": file["file_url"]})
    return documents, bid_security_required


def tender_documents(lot):
    return unified_documents(lot)


class DownloadError(DownloadFailedError):
    """Backward-compatible alias for DownloadFailedError."""


def document_bytes(document):
    url = document["url"]
    parts = urlsplit(url)
    # Allow *.goszakup.gov.kz ONLY for direct file download URLs (/files/download_file/...)
    # returned by zakup.gov.kz's unified API (general-files/).
    is_unified = parts.hostname == "zakup.gov.kz"
    is_file_cdn = bool(
        parts.hostname
        and (parts.hostname == "goszakup.gov.kz" or parts.hostname.endswith(".goszakup.gov.kz"))
        and parts.path.startswith("/files/download_file/")
    )
    if parts.scheme != "https" or not (is_unified or is_file_cdn):
        raise ValueError(f"Unexpected document host or legacy portal URL: {url}")
    last = None
    for timeout in (30, 60, 90):
        try:
            with urlopen(url, timeout=timeout) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            last = error
            if isinstance(error, HTTPError) and error.code < 500:
                break
    raise DownloadError(
        f"Could not download {url} ({last}). Host {parts.hostname} may be down.",
        platform="goszakup",
    )


def document_text(document):
    return extract_text(document_bytes(document), document.get("name", ""))


def brief_lot(lot_number, kind, announcement=None, save_dir=None):
    lot = resolve_lot(lot_number, announcement)
    documents, bid_security_required = tender_documents(lot)
    if save_dir is not None:
        save_dir = Path(save_dir)
        save_dir.mkdir(parents=True, exist_ok=True)
        saved = {}
        kinds = [kind] if kind else ["spec", "contract"]
        for doc_kind in kinds:
            saved[doc_kind] = []
            for idx, document in enumerate(documents[doc_kind], 1):
                try:
                    raw = document_bytes(document)
                except DownloadFailedError as error:
                    saved[doc_kind].append({
                        "name": document["name"],
                        "url": document["url"],
                        "error": str(error),
                    })
                    continue
                ext = detect_extension(raw, document.get("name", ""))
                stem = doc_kind if idx == 1 else f"{doc_kind}_{idx}"
                raw_path = save_dir / f"{stem}{ext}"
                raw_path.write_bytes(raw)
                try:
                    text = extract_text(raw, document.get("name", ""))
                except (ValueError, ExtractFailedError, BadZipFile, ElementTree.ParseError, subprocess.SubprocessError) as error:
                    saved[doc_kind].append({
                        "name": document["name"],
                        "raw": str(raw_path),
                        "extract_error": str(error),
                    })
                    continue
                txt_path = save_dir / f"{stem}.txt"
                txt_path.write_text(text, encoding="utf-8")
                saved[doc_kind].append({
                    "name": document["name"],
                    "raw": str(raw_path),
                    "text": str(txt_path),
                    "chars": len(text),
                    "lines": len(text.splitlines()),
                })
        print(json.dumps({
            **lot_summary(lot),
            "bid_security_required": bid_security_required,
            "saved": saved,
        }, ensure_ascii=False))
        return
    if kind is None:
        print(json.dumps({
            **lot_summary(lot),
            "bid_security_required": bid_security_required,
            "documents": documents,
        }, ensure_ascii=False))
        return
    if not documents[kind]:
        raise NotFoundError(
            f"No public {kind} document for this lot. Open {lot_summary(lot)['url']}.",
            platform="goszakup",
        )
    printed = 0
    last_error = None
    for document in documents[kind]:
        try:
            content = document_text(document)
        except (ValueError, ExtractFailedError) as error:
            last_error = error
            print(f"Skipping {document['name']}: {error}", file=sys.stderr)
            continue
        if not content:
            last_error = ExtractFailedError(
                f"No extractable text in {document['url']}. Open the file to review it.",
                platform="goszakup",
            )
            print(str(last_error), file=sys.stderr)
            continue
        print(f"{document['name']}\n{document['url']}\n{content}")
        printed += 1
    if not printed and last_error is not None:
        if isinstance(last_error, ZakupError):
            raise last_error
        raise ExtractFailedError(str(last_error), platform="goszakup")


def parse_protocol_bids(text):
    bids = []
    ru_idx = text.find("Потенциальными поставщиками представлены следующие ценовые предложения")
    section = text[ru_idx:] if ru_idx != -1 else text
    pattern = re.compile(
        r"(?m)^\s*(\d+)\s+(.+?)\s+(\d{12})\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}:\d{2})"
    )
    for m in pattern.finditer(section):
        bids.append({
            "rank": int(m.group(1)),
            "supplier": re.sub(r"\s+", " ", m.group(2)).strip(),
            "bin": m.group(3),
            "price_kzt": float(m.group(4)),
            "antidumping_kzt": float(m.group(5)),
            "submitted_at": m.group(7),
        })
    return bids


def cabinet_results(cabinet_ann_id, session, save_dir=None):
    url = f"{ORIGIN}/cabinet/announcement/{cabinet_ann_id}"
    resolved_save_dir = None
    if save_dir is not None:
        resolved_save_dir = Path(save_dir).resolve()
        resolved_save_dir.mkdir(parents=True, exist_ok=True)
    code = (
        "async page => {"
        f"const targetUrl = {json.dumps(url)};"
        f"const saveDir = {json.dumps(str(resolved_save_dir)) if resolved_save_dir else 'null'};"
        f"return ({CABINET_RESULTS_CODE})(page);"
        "}"
    )
    try:
        proc = subprocess.run(
            ["playwright-cli", f"-s={session}", "--raw", "run-code", code],
            capture_output=True, text=True, timeout=60, check=True,
        )
        res = json.loads(proc.stdout)
    except (FileNotFoundError, subprocess.SubprocessError, ValueError) as exc:
        raise BrowserUnavailableError(
            "Unable to read cabinet results. Run `zakup-goszakup login` first.",
            platform="goszakup",
        ) from exc
    if isinstance(res, dict) and "error" in res:
        if res.get("session_expired"):
            raise SessionExpiredError(res["error"], platform="goszakup", hint="Run `zakup-goszakup login`.")
        raise PortalParseError(res["error"], platform="goszakup")
    if res.get("saved_pdf"):
        pdf_path = Path(res["saved_pdf"])
        txt = extract_text(pdf_path.read_bytes(), pdf_path.name)
        txt_path = pdf_path.with_suffix(".txt")
        txt_path.write_text(txt, encoding="utf-8")
        res["saved_text"] = str(txt_path)
        res["bids"] = parse_protocol_bids(txt)
    return res


def lot_results(lot_number, announcement=None, cabinet=False, save_protocol=None, session="egov"):
    lot = resolve_lot(lot_number.strip(), announcement)
    announcement_id = numeric_id(str(lot["announcement_id"]))
    lot_id = numeric_id(str(lot["id"]))
    base = f"announcements/{announcement_id}"
    with ThreadPoolExecutor(max_workers=3) as pool:
        winners, protocols, contracts = pool.map(public_json, (
            f"{base}/winners/", f"{base}/protocols/", f"{base}/contracts/",
        ))
    winner = next((row for row in winners["result"] if str(row["lot"]["id"]) == lot_id), None)
    if winner is None and winners["next"]:
        raise PortalParseError("Open the announcement to check the full winners list.", platform="goszakup")
    if not isinstance(protocols, list) or not isinstance(contracts, list):
        raise PortalParseError("Unexpected public protocol or contract response.", platform="goszakup")
    out = {
        "announcement_number": str(lot["announcement_number"]).strip(),
        "lot_number": str(lot["lot_number"]).strip(),
        "lot_status": lot["status_name"],
        "results_publication_date": lot["results_publication_date"],
        "main_winner": winner["main_winner"] if winner else None,
        "second_winner": winner["second_winner"] if winner else None,
        "announcement_protocol_count": len(protocols),
        "announcement_contract_count": len(contracts),
        "url": f"{ORIGIN}/announcement/{announcement_id}#lot-{lot_id}",
    }
    if cabinet or save_protocol is not None:
        cab_id = numeric_id(str(lot["announcement_number"]).strip().split("-")[0])
        out["cabinet"] = cabinet_results(cab_id, session, save_protocol)
    print(json.dumps(out, ensure_ascii=False))


def build_parser():
    common = ZakupArgumentParser(add_help=False, platform="goszakup")
    common.add_argument("--json", dest="json_output", action="store_true", help="output structured JSON")

    parser = ZakupArgumentParser(
        prog="zakup-goszakup",
        description="Goszakup (zakup.gov.kz) procurement CLI.",
        platform="goszakup",
    )
    parser.add_argument("--json", dest="json_output", action="store_true", help="output structured JSON")
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("preflight", parents=[common], help="verify local signing services, USB keyfile, and session")
    check.add_argument("--session", type=session_name, default="egov")
    check.add_argument("--p12", type=Path, default=None, help="optional path to local .p12 certificate to verify")

    signin = commands.add_parser("login", parents=[common], help="sign in using KeePassXC and a local certificate")
    signin.add_argument("--session", type=session_name, default="egov")
    signin.add_argument("--p12", type=Path, default=None, help="path to local .p12 certificate (required)")
    signin.add_argument("--certificate-entry", default="/eGov")
    signin.add_argument("--portal-entry", default="/zakup")
    signin.add_argument("--account-type", choices=["ENTREPRENEUR", "INDIVIDUAL"], default="ENTREPRENEUR")

    search = commands.add_parser("search", parents=[common], help="print the Goszakup lot search URL")
    search.add_argument("query", help="lot keyword or phrase")

    find = commands.add_parser("find", parents=[common], help="list open Goszakup lots accepting bids")
    find.add_argument("keywords", nargs="*", help="search terms (default: website procurement)")
    find.add_argument("--keywords", dest="keyword_sets", action="append", default=[], help="load keywords/<NAME>.yaml")
    find.add_argument("--limit", type=positive_limit, default=5, help="maximum lots (default: 5)")
    find.add_argument("--workspace", type=Path, help="procurement workspace")
    find.add_argument("--per-keyword", action="store_true", help="apply the limit to each keyword")
    find.add_argument("--stream", action="store_true", help="emit unique JSON Lines as queries finish")
    find.add_argument("--strict", action="store_true", help="keep only lots whose title contains every word")
    find.add_argument("--new", action="store_true", help="skip lots already being reviewed or tracked")
    find.add_argument("--no-prune", action="store_true", help="skip auto-moving expired 1_selecting/ items to 1_giveup/")
    find.add_argument("--no-filters", action="store_true", help="bypass keyword YAML filters: rules")
    find.add_argument("--max-budget", type=lambda value: int(numeric_id(value)), metavar="KZT", help="maximum lot budget in KZT")

    prune = commands.add_parser("prune", parents=[common], help="move expired or invalid 1_selecting/ items to 1_giveup/")
    prune.add_argument("--workspace", type=Path, help="procurement workspace")
    prune.add_argument("--dry-run", action="store_true", help="show what would be moved without modifying files")

    brief = commands.add_parser("brief", parents=[common], help="show public lot details and official document links")
    brief.add_argument("lot", help="published lot number")
    brief.add_argument("--announcement", help="disambiguate repeated announcements, e.g. 18047647-2")
    brief.add_argument("--text", choices=["spec", "contract"], help="extract DOCX or PDF text")
    brief.add_argument("--save", type=Path, help="download spec/contract files and extract .txt into DIR")

    inspect_cmd = commands.add_parser("inspect", parents=[common], help="inspect a Goszakup lot (alias of brief)")
    inspect_cmd.add_argument("lot", help="published lot number")
    inspect_cmd.add_argument("--announcement", help="disambiguate repeated announcements")
    inspect_cmd.add_argument("--text", choices=["spec", "contract"], help="extract DOCX or PDF text")
    inspect_cmd.add_argument("--save", type=Path, help="download spec/contract files into DIR")

    results = commands.add_parser("results", parents=[common], help="look up public or cabinet award results by lot number")
    results.add_argument("lot", help="published lot number, e.g. 89253234-ЗЦП1")
    results.add_argument("--announcement", help="disambiguate repeated announcements")
    results.add_argument("--cabinet", action="store_true", help="also read authenticated cabinet protocols/winners")
    results.add_argument("--save-protocol", type=Path, help="download protocol PDF/TXT and parse bidder table into DIR")
    results.add_argument("--session", type=session_name, default="egov")

    status = commands.add_parser("status", parents=[common], help="read the persisted application status")
    status.add_argument("announcement", type=numeric_id, help="numeric URL ID (omit the -1 suffix)")
    status.add_argument("application", type=numeric_id)
    status.add_argument("--session", type=session_name, default="egov")

    discover = commands.add_parser("discover", parents=[common], help="search Goszakup using selecting.md or keyword sets and save candidates to 1_selecting/")
    discover.add_argument("--workspace", type=Path, default=None)
    discover.add_argument("--keyword", action="append", default=[], help="explicit search keyword (repeatable)")
    discover.add_argument("--keywords", "--profile", dest="keyword_sets", action="append", default=[], help="keyword set name (keywords/<NAME>.yaml)")
    discover.add_argument("--limit", type=positive_limit, default=25)
    discover.add_argument("--strict", action="store_true")
    discover.add_argument("--max-budget", type=lambda value: int(numeric_id(value)), default=None)
    discover.add_argument("--no-prune", action="store_true")
    discover.add_argument("--no-filters", action="store_true", help="bypass keyword YAML filters: rules")

    bench = commands.add_parser("benchmark", parents=[common], help="historical price & competitor benchmark for completed lots")
    bench.add_argument("--tru", default=None, help="ENS-TRU code, e.g. 620230.000.000003")
    bench.add_argument("--query", default=None, help="search query text")
    bench.add_argument("--limit", type=positive_limit, default=20, help="maximum completed lots to analyze (default: 20)")

    listing = commands.add_parser("list", parents=[common], help="list tracked lot folders in the workspace")
    listing.add_argument("state", nargs="?", choices=STATE_CHOICES)
    listing.add_argument("--workspace", type=Path, default=None)

    move = commands.add_parser("move", parents=[common], help="move a tracked lot folder between states")
    move.add_argument("announcement")
    move.add_argument("lot")
    move.add_argument("state", choices=STATE_CHOICES)
    move.add_argument("--evidence", required=True)
    move.add_argument("--workspace", type=Path, default=None)
    move.add_argument("--no-specialists", action="store_true")
    move.add_argument("--no-material-resources", action="store_true")

    scan = commands.add_parser("scan-docs", parents=[common], help="scan lot docs for keyword set tech_doc_terms")
    scan.add_argument("path", type=Path, help="lot folder, docs/ directory, or document file")
    scan.add_argument("--keywords", dest="keyword_sets", action="append", default=[], help="keyword set name(s)")
    scan.add_argument("--workspace", type=Path, default=None)

    return parser


def _run_discover(args):
    workspace = resolve_workspace(args.workspace, required=True)
    if not args.no_prune:
        pruned = prune_selecting(workspace)
        for item in pruned["moved"]:
            print(
                f"Auto-moved {Path(item['dir']).parent.name}/{Path(item['dir']).name} -> "
                f"1_giveup/{Path(item['dest']).name} ({item['reason']})",
                file=sys.stderr,
            )
    loaded_sets = []
    if args.keyword:
        keywords = list(dict.fromkeys(args.keyword))
    elif args.keyword_sets:
        keywords, loaded_sets = resolve_workspace_keywords(workspace, platform="goszakup", keyword_sets=args.keyword_sets)
    else:
        keywords, loaded_sets = resolve_workspace_keywords(workspace, platform="goszakup")

    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    partial_err = None
    with redirect_stdout(buf):
        try:
            find_lots(
                keywords,
                args.limit,
                workspace,
                new_only=True,
                max_budget=args.max_budget,
                strict=args.strict or bool(args.keyword or args.keyword_sets),
                per_keyword=bool(args.keyword or args.keyword_sets),
                stream=False,
                keyword_sets=loaded_sets,
                no_filters=args.no_filters,
            )
        except ZakupError as exc:
            if exc.code == "PARTIAL_SEARCH_FAILURE":
                partial_err = exc
            else:
                raise
    rows = json.loads(buf.getvalue() or "[]")
    save_candidates(workspace, rows)
    if partial_err is not None:
        raise partial_err


def main(argv=None):
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    try:
        args = parser.parse_args(raw_argv)
        want_json = bool(getattr(args, "json_output", False)) or want_json
        if args.command == "preflight":
            preflight(args)
        elif args.command == "login":
            login(args)
        elif args.command == "search":
            params = urlencode({"limit": 20, "q": args.query, "system_id__in": "1__2__3__6__7"})
            print(f"{ORIGIN}/home/lots?{params}")
        elif args.command == "status":
            application_status(args)
        elif args.command == "results":
            lot_results(args.lot, args.announcement, args.cabinet, args.save_protocol, args.session)
        elif args.command == "prune":
            workspace = resolve_workspace(args.workspace, required=True)
            report = prune_selecting(workspace, dry_run=args.dry_run)
            if args.json_output:
                print(json.dumps(report, ensure_ascii=False))
            else:
                verb = "Would move" if args.dry_run else "Moved"
                for item in report["moved"]:
                    src_parent = Path(item["dir"]).parent.name
                    print(f"{verb} {src_parent}/{Path(item['dir']).name} -> 1_giveup/{Path(item['dest']).name} ({item['reason']})")
                for item in report["errors"]:
                    src_parent = Path(item["dir"]).parent.name
                    print(f"Error checking {src_parent}/{Path(item['dir']).name}: {item['reason']}", file=sys.stderr)
                suffix = " (dry-run)" if args.dry_run else ""
                print(
                    f"Prune{suffix}: {len(report['moved'])} moved, "
                    f"{len(report['kept'])} kept, {len(report['errors'])} errors."
                )
        elif args.command == "find":
            workspace = resolve_workspace(args.workspace, required=False)
            if not args.no_prune and workspace is not None:
                pruned = prune_selecting(workspace)
                for item in pruned["moved"]:
                    src_parent = Path(item["dir"]).parent.name
                    print(
                        f"Auto-moved {src_parent}/{Path(item['dir']).name} -> "
                        f"1_giveup/{Path(item['dest']).name} ({item['reason']})",
                        file=sys.stderr,
                    )
            keywords = list(args.keywords)
            loaded_sets = []
            if args.keyword_sets:
                resolved_kw, loaded_sets = resolve_workspace_keywords(
                    workspace, platform="goszakup", keyword_sets=args.keyword_sets
                )
                keywords = list(dict.fromkeys([*keywords, *resolved_kw]))
            find_kwargs = {}
            if loaded_sets or args.no_filters:
                find_kwargs["keyword_sets"] = loaded_sets
                find_kwargs["no_filters"] = args.no_filters
            find_lots(
                keywords,
                args.limit,
                workspace,
                args.new,
                args.max_budget,
                args.strict,
                args.per_keyword or args.stream,
                args.stream,
                **find_kwargs,
            )
        elif args.command == "benchmark":
            report = benchmark_lots(tru=args.tru, query=args.query, limit=args.limit)
            if args.json_output:
                print(json.dumps(report, ensure_ascii=False))
            else:
                print(format_benchmark_report(report))
        elif args.command in ("brief", "inspect"):
            brief_lot(args.lot, args.text, args.announcement, args.save)
        elif args.command == "discover":
            _run_discover(args)
        elif args.command == "list":
            workspace = resolve_workspace(args.workspace, required=True)
            records = list_records(workspace, args.state)
            if args.json_output:
                print(json.dumps([str(p) for p in records], ensure_ascii=False))
            else:
                for path in records:
                    print(path)
        elif args.command == "move":
            workspace = resolve_workspace(args.workspace, required=True)
            dest = move_record(
                workspace,
                args.announcement,
                args.lot,
                args.state,
                evidence=args.evidence,
                no_specialists=args.no_specialists,
                no_material_resources=args.no_material_resources,
            )
            if args.json_output:
                print(json.dumps({"moved_to": str(dest)}, ensure_ascii=False))
            else:
                print(dest)
        elif args.command == "scan-docs":
            workspace = resolve_workspace(args.workspace, required=False)
            report = scan_docs(args.path, args.keyword_sets or None, workspace=workspace)
            if args.json_output:
                print(json.dumps(report, ensure_ascii=False))
            else:
                print(format_scan_docs_report(report))
        return 0
    except ZakupError as err:
        return handle_cli_error(err, as_json=want_json)
    except (URLError, TimeoutError) as err:
        return handle_cli_error(classify_network_error(err, platform="goszakup"), as_json=want_json)
    except (ValueError, KeyError, TypeError, BadZipFile, ElementTree.ParseError) as err:
        return handle_cli_error(PortalParseError(str(err), platform="goszakup"), as_json=want_json)
    except OSError as err:
        return handle_cli_error(WorkspaceConfigError(str(err), platform="goszakup"), as_json=want_json)


if __name__ == "__main__":
    raise SystemExit(main())
