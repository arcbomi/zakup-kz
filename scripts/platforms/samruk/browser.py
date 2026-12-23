"""Manage reusable public Firefox sessions and bounded Samruk queries."""

from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from uuid import uuid4

from platforms.samruk.records import ORIGIN
from zakup_core.errors import BrowserUnavailableError, PortalParseError

BROWSER_SEARCH = Path(__file__).with_name("samruk-browser.js").read_text(encoding="utf-8")


@contextmanager
def browser_session():
    command = ["playwright-cli", f"-s=samruk-search-{uuid4().hex[:12]}"]
    with TemporaryDirectory(prefix="samruk-search-") as directory:
        try:
            call_browser(command, ["open", "about:blank", "--browser=firefox"], directory, 45)
            yield command, directory
        finally:
            try:
                subprocess.run(
                    command + ["close"], cwd=directory, capture_output=True, timeout=10
                )
            except (OSError, subprocess.TimeoutExpired):
                pass


def browser_search(session, *, keywords=(), limit=20, all_status=False, works_only=False,
                   radar_status=None, details=False, announcements=(), lots=(),
                   announcement_lots=(), matches=(), skip_ids=(), response_timeout=25):
    status = radar_status or ("ALL" if all_status else "PUBLISHED")
    params = {"adst": status, "lst": "ALL" if all_status else "PUBLISHED"}
    if works_only:
        params["w"] = "true"
    config = {
        "url": f"{ORIGIN}/?{urlencode(params)}",
        "phrases": keywords, "announcements": announcements, "lots": lots,
        "announcementLots": announcement_lots, "matches": matches, "limit": limit, "skipIds": skip_ids,
        "allStatus": all_status, "worksOnly": works_only, "details": details,
        "responseTimeout": response_timeout * 1000,
        "bodyTimeout": min(20, response_timeout) * 1000,
        "queryTimeout": max(55, response_timeout * 2) * 1000,
    }
    javascript = BROWSER_SEARCH.replace("SEARCH_CONFIG", json.dumps(config))
    command, directory = session
    output = call_browser(command, ["run-code", javascript, "--raw"], directory, max(75, response_timeout * 2 + 25))
    try:
        result = json.loads(output)
    except ValueError as exc:
        raise PortalParseError("Samruk-Kazyna returned non-JSON browser output", platform="samruk") from exc
    if not isinstance(result, dict) or not isinstance(result.get("rows"), list):
        raise PortalParseError("Samruk-Kazyna returned unexpected result data", platform="samruk")
    return result


def call_browser(command, args, directory, timeout):
    try:
        result = subprocess.run(
            command + args, cwd=directory, capture_output=True, text=True, timeout=timeout
        )
    except FileNotFoundError as exc:
        raise BrowserUnavailableError(
            "playwright-cli is required for Samruk-Kazyna search.",
            platform="samruk",
            hint="Install playwright-cli and Firefox browser support.",
        ) from exc
    if result.returncode:
        output = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(output[-500:] or f"playwright-cli exited with code {result.returncode}")
    return result.stdout.strip()
