"""Public EurasianTech-Tender (eurasiantech-tender.kz) search and summaries."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from zakup_core.errors import (
    PartialSearchFailureError,
    PortalParseError,
    ZakupError,
    classify_network_error,
)
from zakup_core.keywords import apply_keyword_filters, format_filter_summary
from zakup_core.workspace import ALMATY, state_dirs_for_read, tracked_lots

ORIGIN = "https://eurasiantech-tender.kz"
TABS = {
    "active": ("/Home/Purchases", "Опубликован"),
    "archive": ("/Home/Arhiv", "Завершен"),
    "canceled": ("/Home/Canceled", "Отменен"),
}
HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}
TITLE_HEAD_RE = re.compile(r"^\s*№\s*([0-9]+)\s*-\s*([^\n\r]+?)(?:\s*[\n\r]+\s*(.*))?$", re.S)
ID_FROM_HREF_RE = re.compile(r"/(Purchase|Auction)/Index/([0-9]+)", re.I)
PAGE_NUM_RE = re.compile(r"Filter\.PageNumber=([0-9]+)")


def search_url(query="", tab="active", page=1, page_size=20, sort=1, max_budget=None):
    if tab not in TABS:
        raise ValueError(f"Unsupported eurasiantech tab: {tab}")
    path, _ = TABS[tab]
    params = {
        "Filter.FilterString": query,
        "Filter.PageNumber": page,
        "Filter.PageSize": page_size,
        "Filter.SortOption": sort,
    }
    if max_budget is not None:
        params["Filter.Total_max"] = int(max_budget)
    return f"{ORIGIN}{path}?{urlencode(params)}"


def fetch_html(url):
    last_error = None
    for timeout in (15, 30, 60):
        try:
            request = Request(url, headers=HEADERS)
            with urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504):
                raise classify_network_error(error, platform="eurasiantech") from error
            last_error = error
        except (URLError, TimeoutError, HTTPException, OSError) as error:
            last_error = error
        time.sleep(2)
    raise classify_network_error(last_error, platform="eurasiantech") from last_error


def parse_amount(raw):
    text = re.sub(r"\s+", "", (raw or "").replace("\xa0", "")).replace(",", ".")
    if not text or text.lower() == "скрыто":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_almaty_dt(raw):
    text = " ".join((raw or "").split())
    if not text:
        return None
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=ALMATY).isoformat()
        except ValueError:
            continue
    return None


class _PurchaseGridParser(HTMLParser):
    """Parse rows and pagination from <div id='purchase_grid'> HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found_grid = False
        self.in_grid = False
        self.grid_depth = 0
        self.in_tbody = False
        self.in_tr = False
        self.in_td = False
        self.in_pager = False
        self.pager_depth = 0
        self.rows = []
        self.current_row = []
        self.current_cell_parts = []
        self.current_href = None
        self.max_page = 1

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if tag == "div":
            if not self.in_grid and attr_map.get("id") == "purchase_grid":
                self.found_grid = True
                self.in_grid = True
                self.grid_depth = 1
                return
            if self.in_grid:
                self.grid_depth += 1
            cls = attr_map.get("class") or ""
            if not self.in_pager and ("pager" in cls.split() or "pagination-ssrs" in cls.split()):
                self.in_pager = True
                self.pager_depth = 1
                return
            if self.in_pager:
                self.pager_depth += 1

        if self.in_pager and tag == "a":
            href = attr_map.get("href") or ""
            match = PAGE_NUM_RE.search(href)
            if match:
                self.max_page = max(self.max_page, int(match.group(1)))

        if not self.in_grid:
            return
        if tag == "tbody":
            self.in_tbody = True
        elif self.in_tbody and tag == "tr":
            self.in_tr = True
            self.current_row = []
            self.current_href = None
        elif self.in_tr and tag == "td":
            self.in_td = True
            self.current_cell_parts = []
        elif self.in_td and tag == "br":
            self.current_cell_parts.append("\n")
        elif self.in_td and tag == "a" and self.current_href is None:
            href = attr_map.get("href") or ""
            if ID_FROM_HREF_RE.search(href):
                self.current_href = href
        elif self.in_td and tag in ("p", "div"):
            if self.current_cell_parts and not self.current_cell_parts[-1].endswith("\n"):
                self.current_cell_parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "div":
            if self.in_grid:
                self.grid_depth -= 1
                if self.grid_depth <= 0:
                    self.in_grid = False
                    self.in_tbody = False
                    self.in_tr = False
                    self.in_td = False
            if self.in_pager:
                self.pager_depth -= 1
                if self.pager_depth <= 0:
                    self.in_pager = False
            return

        if not self.in_grid:
            return
        if tag == "tbody":
            self.in_tbody = False
        elif tag == "tr" and self.in_tr:
            self.in_tr = False
            if self.current_row:
                self.rows.append((self.current_href, self.current_row))
            self.current_row = []
            self.current_href = None
        elif tag == "td" and self.in_td:
            self.in_td = False
            text = "".join(self.current_cell_parts)
            lines = [" ".join(line.split()) for line in text.splitlines()]
            cleaned = "\n".join(line for line in lines if line)
            self.current_row.append(cleaned)
            self.current_cell_parts = []

    def handle_data(self, data):
        if self.in_td:
            self.current_cell_parts.append(data)


def parse_listing_html(html_text, tab="active"):
    if tab not in TABS:
        raise ValueError(f"Unsupported eurasiantech tab: {tab}")
    _, status_label = TABS[tab]
    parser = _PurchaseGridParser()
    parser.feed(html_text)
    parser.close()
    if not parser.found_grid:
        raise PortalParseError(
            "eurasiantech listing grid not found (unexpected or login page)",
            platform="eurasiantech",
        )

    items = []
    for href, cells in parser.rows:
        if len(cells) < 5 or not href:
            continue
        id_match = ID_FROM_HREF_RE.search(href)
        if not id_match:
            continue
        kind = id_match.group(1).lower()
        purchase_id = id_match.group(2)
        first_cell = cells[0]
        head_match = TITLE_HEAD_RE.match(first_cell)
        if head_match:
            announcement = head_match.group(1).strip()
            method = head_match.group(2).strip()
            title = " ".join((head_match.group(3) or "").split()) or first_cell.replace("\n", " ")
        else:
            announcement = purchase_id
            method = "Торги" if kind == "auction" else ""
            title = " ".join(first_cell.split())
        normalized_href = href if href.startswith("/") else f"/{href}"
        items.append({
            "platform": "eurasiantech",
            "id": purchase_id,
            "announcement": announcement,
            "lot": purchase_id,
            "title": title,
            "lot_title": title,
            "lot_title_kk": None,
            "buyer": cells[2],
            "location": "",
            "budget_kzt": parse_amount(cells[1]),
            "method": method,
            "status": status_label,
            "start_almaty": parse_almaty_dt(cells[3]),
            "deadline_almaty": parse_almaty_dt(cells[4]),
            "url": f"{ORIGIN}{normalized_href}",
        })
    return items, parser.max_page


def tracked_eurasiantech(workspace, include_selecting):
    if not workspace or not Path(workspace).is_dir():
        return set(), set()
    workspace = Path(workspace)
    excluded_lots, excluded_announcements = tracked_lots(workspace, include_selecting)

    for giveup_dir in state_dirs_for_read(workspace, "1_giveup"):
        for record in giveup_dir.glob("*.md"):
            if not record.is_file():
                continue
            text = record.read_text(encoding="utf-8", errors="ignore")
            for match in ID_FROM_HREF_RE.finditer(text):
                excluded_lots.add(match.group(2))
            for match in re.finditer(r"\b000[0-9]{6}\b", text):
                excluded_announcements.add(match.group(0))
        for entry in giveup_dir.glob("*/"):
            if not entry.is_dir():
                continue
            note = entry / "giveup.md"
            if note.is_file():
                text = note.read_text(encoding="utf-8", errors="ignore")
                for match in ID_FROM_HREF_RE.finditer(text):
                    excluded_lots.add(match.group(2))
                for match in re.finditer(r"\b000[0-9]{6}\b", text):
                    excluded_announcements.add(match.group(0))

    directories = []
    for state in ("1_giveup", "3_lost", "2_submitted", "3_won"):
        directories.extend(state_dirs_for_read(workspace, state))
    if include_selecting:
        directories.extend(state_dirs_for_read(workspace, "1_selecting"))
        directories.append(workspace)
    for directory in directories:
        for entry in directory.glob("*/"):
            match = re.match(r"^(?:et[-_]([0-9]{5,9})|(000[0-9]{6}))(?:\b|_)", entry.name, re.I)
            if match:
                token = match.group(1) or match.group(2)
                excluded_lots.add(token)
                excluded_announcements.add(token)
    return excluded_lots, excluded_announcements


def open_purchases(keyword, tab="active", max_budget=None, page_size=100, max_pages=10):
    items = []
    seen_ids = set()
    page = 1
    while page <= max_pages:
        url = search_url(
            query=keyword,
            tab=tab,
            page=page,
            page_size=page_size,
            sort=1,
            max_budget=max_budget,
        )
        html_text = fetch_html(url)
        page_items, max_page = parse_listing_html(html_text, tab=tab)
        if not page_items:
            break
        added = 0
        for item in page_items:
            if item["id"] not in seen_ids:
                seen_ids.add(item["id"])
                items.append(item)
                added += 1
        if added == 0 or page >= max_page:
            break
        page += 1
    return items


def find_lots(
    keywords,
    limit,
    workspace,
    new_only,
    max_budget,
    strict=False,
    per_keyword=False,
    stream=False,
    tab="active",
    *,
    keyword_sets=None,
    no_filters=False,
):
    excluded_lots, excluded_announcements = tracked_eurasiantech(workspace, new_only)
    now = datetime.now(ALMATY)
    candidates = {}
    queries = list(dict.fromkeys(keywords)) if keywords else [""]
    matches_by_keyword = {}
    failures = []
    emitted = set()
    active_sets = [] if no_filters else list(keyword_sets or ())
    filtered_out = []

    with ThreadPoolExecutor(max_workers=3) as pool:
        searches = {
            pool.submit(open_purchases, keyword, tab, max_budget): keyword
            for keyword in queries
        }
        completed = as_completed(searches) if stream else searches
        for search in completed:
            keyword = searches[search]
            try:
                rows = search.result()
            except (ZakupError, URLError, TimeoutError, HTTPException, OSError) as error:
                failures.append(error)
                print(f"Search for {keyword!r} failed: {error}", file=sys.stderr)
                continue
            matches_by_keyword[keyword] = set()
            for item in rows:
                if tab == "active" and item["deadline_almaty"]:
                    if datetime.fromisoformat(item["deadline_almaty"]) <= now:
                        continue
                if (item["id"] in excluded_lots
                        or item["announcement"] in excluded_announcements):
                    continue
                if max_budget is not None and (
                    item["budget_kzt"] is None or float(item["budget_kzt"]) > max_budget
                ):
                    continue
                if strict and keyword:
                    title_words = set(re.findall(r"\w+", (item["title"] or "").casefold()))
                    if not set(re.findall(r"\w+", keyword.casefold())) <= title_words:
                        continue
                if active_sets:
                    _, dropped = apply_keyword_filters([item], active_sets, now=now)
                    if dropped:
                        filtered_out.extend(dropped)
                        continue
                matches_by_keyword[keyword].add(item["id"])
                sort_key = (item["deadline_almaty"] or "9999-12-31T23:59:59+05:00", item["id"])
                candidates[item["id"]] = (sort_key, item)
            if stream:
                matches = sorted(matches_by_keyword[keyword], key=lambda key: candidates[key][0])[:limit]
                for key in matches:
                    if key not in emitted:
                        emitted.add(key)
                        print(json.dumps(candidates[key][1], ensure_ascii=False), flush=True)
                print(f"{keyword!r}: {len(matches)} results", file=sys.stderr, flush=True)

    if filtered_out:
        print(format_filter_summary(filtered_out), file=sys.stderr)

    if failures:
        print(f"Incomplete search: {len(failures)} of {len(searches)} queries failed.", file=sys.stderr)
        if len(failures) == len(searches):
            raise classify_network_error(failures[0], platform="eurasiantech")

    if per_keyword:
        selected = set()
        for matches in matches_by_keyword.values():
            selected.update(sorted(matches, key=lambda key: candidates[key][0])[:limit])
        ordered = sorted((candidates[key] for key in selected), key=lambda entry: entry[0])
    else:
        ordered = sorted(candidates.values(), key=lambda entry: entry[0])[:limit]

    if not ordered and not failures:
        print(f"No eurasiantech-tender.kz items match in tab '{tab}'.", file=sys.stderr)
    if not stream:
        print(json.dumps([item for _, item in ordered], ensure_ascii=False))
    if failures:
        raise PartialSearchFailureError(
            f"Incomplete search: {len(failures)} of {len(searches)} queries failed.",
            platform="eurasiantech",
            details={"failed": len(failures), "total": len(searches)},
        )


def _normalize_identifier(identifier):
    raw = identifier.strip()
    match = ID_FROM_HREF_RE.search(raw)
    if match:
        kind = "Auction" if match.group(1).lower() == "auction" else "Purchase"
        return match.group(2), kind
    if re.fullmatch(r"0*[1-9][0-9]*", raw):
        return raw, "Purchase"
    raise ValueError("Use a numeric eurasiantech-tender.kz purchase ID, announcement number, or URL.")


def resolve_purchase(identifier, tab=None):
    target, _ = _normalize_identifier(identifier)
    tabs_to_check = [tab] if tab else ["active", "archive", "canceled"]
    for current_tab in tabs_to_check:
        rows = open_purchases(target, tab=current_tab, page_size=100, max_pages=2)
        for item in rows:
            if (
                item["id"] == target
                or item["announcement"] == target
                or item["announcement"].lstrip("0") == target.lstrip("0")
            ):
                return item
    for current_tab in tabs_to_check:
        rows = open_purchases("", tab=current_tab, page_size=500, max_pages=1 if current_tab != "active" else 2)
        for item in rows:
            if item["id"] == target or item["announcement"] == target:
                return item
    return None


def brief_purchase(identifier, tab=None):
    target, kind = _normalize_identifier(identifier)
    item = resolve_purchase(target, tab=tab)
    purchase_id = item["id"] if item else target
    detail_url = item["url"] if item else f"{ORIGIN}/{kind}/Index/{purchase_id}"
    return_path = detail_url.replace(ORIGIN, "")
    login_url = f"{ORIGIN}/Identity/Account/Login?{urlencode({'ReturnUrl': return_path})}"
    result = dict(item) if item else {
        "platform": "eurasiantech",
        "id": purchase_id,
        "announcement": None,
        "lot": purchase_id,
        "url": detail_url,
    }
    result["found_in_public_listing"] = item is not None
    result["auth_required"] = True
    result["login_url"] = login_url
    result["sso_provider"] = "EPZ (zakup.gov.kz OAuth2/OIDC)"
    result["documents"] = []
    result["note"] = (
        "Full tender specification, lots, and documents on eurasiantech-tender.kz "
        "require an authenticated session (Email+Password or EPZ SSO)."
    )
    print(json.dumps(result, ensure_ascii=False))
