"""Public Goszakup API, lot search and summaries."""
import json
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

ORIGIN = "https://zakup.gov.kz"
PUBLIC_API = f"{ORIGIN}/api/core/api/public"
ALMATY = ZoneInfo("Asia/Almaty")
WEBSITE_KEYWORDS = ("сайт", "620230.000.000003", "631112.000.000000", "информационной системы")
WEBSITE_NAME = re.compile(r"сайт|хостинг|интернет[- ]ресурс|\bweb\b", re.I)
ANNOUNCEMENT_PREFIX_RE = re.compile(r"^([0-9]+-[0-9]+)")
LOT_NUMBER_RE = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])[0-9]+-[A-ZА-ЯЁ]+[0-9]+(?![0-9A-Za-zА-Яа-яЁё])")


def public_json(path):
    # The public API is intermittently slow (timeouts/503), so retry with growing waits.
    last_error = None
    for timeout in (15, 30, 60):
        try:
            with urlopen(f"{PUBLIC_API}/{path}", timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504):
                raise
            last_error = error
        except (URLError, TimeoutError) as error:
            last_error = error
        time.sleep(2)
    raise last_error


def resolve_lot(lot_number, announcement=None):
    lot_number = lot_number.strip()
    announcement = announcement.strip() if announcement else None
    number, separator, _ = lot_number.upper().partition("-")
    if not re.fullmatch(r"[1-9][0-9]*", number):
        sys.exit("Use the lot number, for example 89253234-ЗЦП1.")
    query = urlencode({"limit": 20, "q": lot_number})
    search = public_json(f"lots/?{query}")
    lots = [lot for lot in search["results"] if (
        lot["lot_number"].strip().upper() == lot_number.upper() if separator else
        lot["lot_number"].strip().partition("-")[0] == number
    )]
    if announcement:
        lots = [lot for lot in lots if lot["announcement_number"].strip() == announcement]
    elif len(lots) > 1:
        active = [lot for lot in lots if (lot.get("status") or {}).get("is_active")]
        if len(active) == 1:
            lots = active
    if len(lots) != 1 or search["next"]:
        if len(lots) > 1:
            anns = ", ".join(lot["announcement_number"].strip() for lot in lots)
            sys.exit(f"Multiple announcements match {lot_number}: {anns}. Pass --announcement.")
        sys.exit("Could not resolve a unique lot. Use its full published number.")
    return lots[0]


def lot_summary(lot):
    deadline = lot["offer_end_date"]
    return {
        "announcement": lot["announcement_number"].strip(),
        "lot": lot["lot_number"].strip(),
        "title": lot["announcement_name_ru"] or lot["name_ru"],
        "lot_title": lot.get("name_ru"),
        "lot_title_kk": lot.get("name_kk"),
        "buyer": ", ".join(customer["name_ru"] for customer in lot["customers"])
        or lot["organization_name"],
        "location": ", ".join(address["name_ru"] for address in lot["delivery_addresses"]),
        "budget_kzt": lot["total_price"],
        "method": lot["purchase_method_name"],
        "status": lot["status_name"],
        "deadline_almaty": datetime.fromisoformat(deadline).astimezone(ALMATY).isoformat()
        if deadline else None,
        "url": f"{ORIGIN}/announcement/{lot['announcement_id']}#lot-{lot['id']}",
    }


WORKSPACE_MARKERS = ("selecting", "lost", "giveup", "review")


def procurement_workspace():
    current = Path.cwd()
    for directory in (current, *current.parents):
        if any((directory / name).is_dir() for name in WORKSPACE_MARKERS):
            return directory
    default = Path.home() / "zakup"
    return default if default.is_dir() else None


def tracked_lots(workspace, include_selecting):
    lots, announcements = set(), set()
    if not workspace or not workspace.is_dir():
        return lots, announcements
    giveup_dir = workspace / "giveup"
    for record in giveup_dir.glob("*.md"):
        if not record.is_file():
            continue
        numbers = LOT_NUMBER_RE.findall(record.read_text(encoding="utf-8", errors="ignore").upper())
        lots.update(numbers)
        if not numbers and re.fullmatch(r"[0-9]+-[0-9]+", record.stem):
            announcements.add(record.stem)
    for entry in giveup_dir.glob("*/"):
        if not entry.is_dir():
            continue
        match = ANNOUNCEMENT_PREFIX_RE.match(entry.name)
        if match:
            announcements.add(match.group(1))
        lots.update(LOT_NUMBER_RE.findall(entry.name.upper()))
    directories = [workspace / "lost"]
    if include_selecting:
        directories.extend([workspace / "selecting", workspace])
    for directory in directories:
        for entry in directory.glob("*/"):
            match = ANNOUNCEMENT_PREFIX_RE.match(entry.name)
            if match:
                announcements.add(match.group(1))
    return lots, announcements


def _extract_dir_lot_numbers(entry):
    found = []
    found.extend(LOT_NUMBER_RE.findall(entry.name.upper()))
    lot_json = entry / "lot.json"
    if lot_json.is_file():
        raw = lot_json.read_text(encoding="utf-8", errors="ignore")
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                for key in ("lot_number", "lot"):
                    val = data.get(key)
                    if isinstance(val, str):
                        found.extend(LOT_NUMBER_RE.findall(val.upper()))
        except ValueError:
            pass
        found.extend(LOT_NUMBER_RE.findall(raw.upper()))
    for md_file in sorted(entry.glob("*.md")):
        if md_file.is_file():
            found.extend(LOT_NUMBER_RE.findall(md_file.read_text(encoding="utf-8", errors="ignore").upper()))
    return list(dict.fromkeys(found))


def _lot_announcement_number(lot):
    ann_num = lot.get("announcement_number")
    if ann_num:
        return str(ann_num).strip()
    ann_obj = lot.get("announcement")
    if isinstance(ann_obj, dict) and ann_obj.get("number"):
        return str(ann_obj["number"]).strip()
    return ""


def _lot_status_info(lot):
    status_obj = lot.get("status") if isinstance(lot.get("status"), dict) else {}
    status_id = status_obj.get("id")
    status_name = (
        lot.get("status_name")
        or status_obj.get("name_ru")
        or status_obj.get("name")
        or (str(status_id) if status_id is not None else "unknown")
    )
    return status_id, status_name


def _parse_deadline(value):
    if not value:
        return None, None
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None, None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ALMATY)
    dt_almaty = dt.astimezone(ALMATY)
    return dt_almaty, dt_almaty.isoformat()


def _format_budget(value):
    if value is None:
        return "unknown"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{int(num):,}" if num.is_integer() else f"{num:,.2f}"


def _unique_dest(giveup_dir, name):
    dest = giveup_dir / name
    if not dest.exists():
        return dest
    suffix = 2
    while True:
        candidate = giveup_dir / f"{name}_{suffix}"
        if not candidate.exists():
            return candidate
        suffix += 1


def _write_giveup_note(giveup_dir, ann, entry_name, dest_name, now, reason, lot_obj, fallback_lot):
    note_path = giveup_dir / f"{ann}.md"
    if note_path.exists():
        return
    if lot_obj:
        customers = lot_obj.get("customers") or []
        buyer = ", ".join(c.get("name_ru", "") for c in customers if isinstance(c, dict) and c.get("name_ru"))
        buyer = buyer or lot_obj.get("organization_name") or ""
        title_or_buyer = lot_obj.get("announcement_name_ru") or lot_obj.get("name_ru") or buyer or entry_name
        lot_str = (lot_obj.get("lot_number") or "").strip() or fallback_lot or "unknown"
        method = lot_obj.get("purchase_method_name") or "unknown"
        budget = _format_budget(lot_obj.get("total_price"))
        _, status_name = _lot_status_info(lot_obj)
        _, deadline_almaty = _parse_deadline(lot_obj.get("offer_end_date"))
        deadline_str = deadline_almaty or "unknown"
        ann_id = lot_obj.get("announcement_id")
        lot_id = lot_obj.get("id")
        url = f"{ORIGIN}/announcement/{ann_id}#lot-{lot_id}" if ann_id and lot_id else None
    else:
        title_or_buyer = entry_name
        lot_str = fallback_lot or "unknown"
        method = "unknown"
        budget = "unknown"
        status_name = "not found"
        deadline_str = "unknown"
        url = None

    sources = (
        f"[Official announcement]({url}) · [Archived folder]({dest_name}/)"
        if url
        else f"[Archived folder]({dest_name}/)"
    )
    content = (
        f"# {ann} · {title_or_buyer}\n\n"
        f"- Decision — auto-moved from `selecting/` to `giveup/` on {now.strftime('%Y-%m-%d')} (Almaty time): {reason}.\n"
        f"- Lot `{lot_str}` · {method} · budget `{budget} KZT`.\n"
        f"- Status — `{status_name}`.\n"
        f"- Bid deadline `{deadline_str}` (Almaty, UTC+5).\n"
        f"- Sources · {sources}\n"
    )
    note_path.write_text(content, encoding="utf-8")


def prune_selecting(workspace, *, now=None, dry_run=False, fetcher=public_json):
    result = {"moved": [], "kept": [], "errors": [], "dry_run": bool(dry_run)}
    if not workspace:
        return result
    workspace = Path(workspace)
    selecting_dir = workspace / "selecting"
    if not selecting_dir.is_dir():
        return result

    if now is None:
        now_dt = datetime.now(ALMATY)
    elif now.tzinfo is None:
        now_dt = now.replace(tzinfo=ALMATY)
    else:
        now_dt = now.astimezone(ALMATY)

    giveup_dir = workspace / "giveup"

    for entry in sorted(selecting_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or not entry.is_dir():
            continue
        match = ANNOUNCEMENT_PREFIX_RE.match(entry.name)
        if not match:
            continue
        ann = match.group(1)
        extracted_lots = _extract_dir_lot_numbers(entry)
        extracted_set = set(extracted_lots)
        fallback_lot = extracted_lots[0] if len(extracted_lots) == 1 else (
            ",".join(extracted_lots) if extracted_lots else None
        )

        matched = []
        try:
            if len(extracted_lots) == 1:
                data = fetcher(f"lots/?limit=20&q={quote(extracted_lots[0])}")
                results = data.get("results") or []
                by_lot = [
                    lot for lot in results
                    if str(lot.get("lot_number") or "").strip().upper() in extracted_set
                ]
                by_lot_and_ann = [lot for lot in by_lot if _lot_announcement_number(lot) == ann]
                matched = by_lot_and_ann or by_lot

            if not matched:
                data = fetcher(f"lots/?limit=20&q={quote(ann)}")
                results = data.get("results") or []
                if extracted_set:
                    by_lot = [
                        lot for lot in results
                        if str(lot.get("lot_number") or "").strip().upper() in extracted_set
                    ]
                    matched = by_lot or [lot for lot in results if _lot_announcement_number(lot) == ann]
                else:
                    matched = [lot for lot in results if _lot_announcement_number(lot) == ann]
        except (URLError, HTTPError, TimeoutError, OSError, RuntimeError, ValueError, TypeError) as exc:
            result["errors"].append({
                "announcement": ann,
                "lot": fallback_lot,
                "dir": str(entry),
                "dest": None,
                "reason": f"error: {exc}",
                "status": None,
                "deadline_almaty": None,
            })
            continue

        if not matched:
            primary_lot = None
            primary_status = None
            primary_deadline = None
            reason = "invalid: not found on zakup.gov.kz"
            is_open = False
        else:
            open_lot = None
            open_status = None
            open_deadline = None
            for lot in matched:
                status_id, status_name = _lot_status_info(lot)
                end_dt, end_almaty = _parse_deadline(lot.get("offer_end_date"))
                if status_id in (7, 9) and end_dt is not None and end_dt > now_dt:
                    open_lot = lot
                    open_status = status_name
                    open_deadline = end_almaty
                    break

            if open_lot is not None:
                is_open = True
                primary_lot = open_lot
                primary_status = open_status
                primary_deadline = open_deadline
                reason = "open"
            else:
                is_open = False
                primary_lot = matched[0]
                _, primary_status = _lot_status_info(primary_lot)
                end_dt, primary_deadline = _parse_deadline(primary_lot.get("offer_end_date"))
                if end_dt is not None and end_dt <= now_dt:
                    reason = f"expired: bid deadline passed ({primary_deadline})"
                    if primary_status:
                        reason = f"{reason} ({primary_status})"
                else:
                    reason = f"invalid: status is {primary_status}"

        lot_label = (
            str(primary_lot.get("lot_number") or "").strip()
            if primary_lot and primary_lot.get("lot_number")
            else fallback_lot
        )

        if is_open:
            result["kept"].append({
                "announcement": ann,
                "lot": lot_label,
                "dir": str(entry),
                "dest": None,
                "reason": reason,
                "status": primary_status,
                "deadline_almaty": primary_deadline,
            })
            continue

        dest = _unique_dest(giveup_dir, entry.name)
        if not dry_run:
            giveup_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(entry), str(dest))
            history_path = dest / "history.jsonl"
            if history_path.is_file():
                record = {
                    "at": now_dt.isoformat(),
                    "from": "selecting",
                    "to": "giveup",
                    "evidence": reason,
                }
                with history_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            else:
                _write_giveup_note(
                    giveup_dir, ann, entry.name, dest.name, now_dt, reason, primary_lot, fallback_lot
                )

        result["moved"].append({
            "announcement": ann,
            "lot": lot_label,
            "dir": str(entry),
            "dest": str(dest),
            "reason": reason,
            "status": primary_status,
            "deadline_almaty": primary_deadline,
        })

    return result


def open_lots(keyword, now):
    lots = []
    offset = 0
    while True:
        query = urlencode({"q": keyword, "status_id__in": "7__9", "system_id__in": 1,
                           "offer_start_date__lte": now.isoformat(), "offer_end_date__gt": now.isoformat(),
                           "limit": 100, "offset": offset})
        data = public_json(f"lots/?{query}")
        lots.extend(data["results"])
        if not data["next"]:
            return lots
        if not data["results"]:
            raise ValueError("empty page with a next link")
        offset += len(data["results"])


def find_lots(keywords, limit, workspace, new_only, max_budget, strict=False, per_keyword=False, stream=False):
    excluded_lots, excluded_announcements = tracked_lots(workspace, new_only)
    now = datetime.now(ALMATY)
    candidates = {}
    queries = keywords or WEBSITE_KEYWORDS
    matches_by_keyword = {}
    failures = []
    emitted = set()
    with ThreadPoolExecutor(max_workers=5) as pool:
        searches = {pool.submit(open_lots, keyword, now): keyword for keyword in dict.fromkeys(queries)}
        completed = as_completed(searches) if stream else searches
        for search in completed:
            keyword = searches[search]
            try:
                lots = search.result()
            except (URLError, TimeoutError) as error:
                failures.append(error)
                print(f"Search for {keyword!r} failed: {error}", file=sys.stderr)
                continue
            matches_by_keyword[keyword] = set()
            for lot in lots:
                start, end = lot["offer_start_date"], lot["offer_end_date"]
                if not start or not end or lot["status"]["id"] not in (7, 9):
                    continue
                if not datetime.fromisoformat(start) <= now < datetime.fromisoformat(end):
                    continue
                if (lot["lot_number"].strip().upper() in excluded_lots
                        or lot["announcement_number"].strip() in excluded_announcements):
                    continue
                if max_budget is not None and (
                    lot["total_price"] is None or float(lot["total_price"]) > max_budget
                ):
                    continue
                if not keywords and keyword == "информационной системы" and not (
                    WEBSITE_NAME.search(lot["announcement_name_ru"] or "")
                ):
                    continue
                if strict and keywords and not re.fullmatch(r"\d{6}\.\d{3}\.\d{6}", keyword):
                    title_words = set(re.findall(r"\w+", " ".join(
                        lot.get(field) or "" for field in
                        ("announcement_name_ru", "name_ru", "announcement_name_kk", "name_kk")
                    ).casefold()))
                    if not set(re.findall(r"\w+", keyword.casefold())) <= title_words:
                        continue
                matches_by_keyword[keyword].add(lot["id"])
                summary = lot_summary(lot)
                local = bool(re.search(r"\bг\.\s*Алматы\b", summary["location"], re.I))
                candidates[lot["id"]] = ((not local, lot["status"]["id"] != 9,
                                          summary["deadline_almaty"]), summary)
            if stream:
                matches = sorted(matches_by_keyword[keyword], key=lambda key: candidates[key][0])[:limit]
                for key in matches:
                    if key not in emitted:
                        emitted.add(key)
                        print(json.dumps(candidates[key][1], ensure_ascii=False), flush=True)
                print(f"{keyword!r}: {len(matches)} results", file=sys.stderr, flush=True)
    if failures:
        print(f"Incomplete search: {len(failures)} of {len(searches)} queries failed.", file=sys.stderr)
        if len(failures) == len(searches):
            raise failures[0]
    if per_keyword:
        selected = set()
        for matches in matches_by_keyword.values():
            selected.update(sorted(matches, key=lambda key: candidates[key][0])[:limit])
        ordered = sorted((candidates[key] for key in selected), key=lambda entry: entry[0])
    else:
        ordered = sorted(candidates.values(), key=lambda entry: entry[0])[:limit]
    if not ordered and not failures:
        print("No lots accepting bids match now (only statuses 7/9 with an open deadline are listed). "
              "Closed or expired lots are excluded; for state-company buyers try zakup.sk.kz.",
              file=sys.stderr)
    if not stream:
        print(json.dumps([item for _, item in ordered], ensure_ascii=False))
    if failures:
        sys.exit(2)
