#!/usr/bin/env python3
"""Search and inspect public Samruk-Kazyna procurement."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from datetime import datetime
import json
import subprocess
import sys
from threading import local

from samruk_browser import browser_search, browser_session
from samruk_records import ADVERT_FILTERS, ALMATY, candidate, radar_candidate, lot_detail


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("keywords", nargs="*", help="Search phrases (quote multi-word phrases)")
    parser.add_argument("--announcement", action="append", type=int, help="radar: look up a known announcement ID directly")
    parser.add_argument("--lot", action="append", type=int, help="inspect a known lot in any status")
    parser.add_argument("--announcement-lots", action="append", type=int, help="inspect lots in a known announcement")
    parser.add_argument("--match", action="append", default=[], help="match any technical phrase/model/TRU in detail after searching the indexed keyword")
    parser.add_argument("--jobs", type=int, default=2, choices=range(1, 4), help="concurrent keyword searches (default: 2)")
    parser.add_argument("--limit", type=int, default=20, help="maximum results per keyword")
    parser.add_argument("--stream", action="store_true", help="emit each unique result as JSON Lines as soon as its query finishes")
    parser.add_argument("--status", choices=ADVERT_FILTERS, help="radar: filter by official advert status selector")
    parser.add_argument("--details", action="store_true", help="radar: load the buyer and discussion dates from each advert")
    parser.add_argument("--works-only", action="store_true", help="restrict search to works procurement")
    parser.add_argument("--all-status", action="store_true",
                        help="radar mode: list announcements in ANY status (preliminary discussion, closed, ...) "
                             "as info only; not importable into review/")
    args = parser.parse_args()
    inspect = bool(args.lot or args.announcement_lots)
    if sum(bool(value) for value in (args.lot, args.announcement_lots, args.announcement)) > 1:
        parser.error("Choose one direct lookup type")
    if inspect and (args.all_status or args.keywords or args.works_only):
        parser.error("Direct lot inspection does not use keyword/radar filters")
    if (args.status or args.details or args.announcement) and not args.all_status:
        parser.error("--status, --details and --announcement require --all-status")
    if args.announcement and (args.keywords or args.status):
        parser.error("--announcement accepts IDs without keywords or a status filter")
    if args.match and (args.all_status or args.works_only or args.lot):
        parser.error("--match requires explicit keyword search or announcement-lot inspection")
    if args.limit < 1:
        parser.error("--limit must be positive")
    keywords = list(dict.fromkeys(keyword.strip() for keyword in args.keywords if keyword.strip()))
    ids = args.announcement or args.lot or args.announcement_lots
    if ids and any(i < 1 for i in ids):
        parser.error("IDs must be positive")
    if not keywords and not ids:
        parser.error("keywords or a direct ID is required")
    lookups = list(dict.fromkeys(ids or keywords))
    workers = local()
    stacks = []

    def init_worker():
        workers.stack = ExitStack()
        workers.session = None
        stacks.append(workers.stack)

    def search_keyword(keyword, timeout, remaining_limit, visited):
        print(f"Searching {keyword!r} (timeout {timeout}s)", file=sys.stderr, flush=True)
        try:
            if workers.session is None:
                workers.session = workers.stack.enter_context(browser_session())
            batch = browser_search(
                workers.session, keywords=[] if ids else [keyword], limit=remaining_limit, skip_ids=visited,
                all_status=args.all_status, works_only=args.works_only,
                radar_status=args.status, details=args.details, matches=args.match,
                announcements=[keyword] if args.announcement else [],
                lots=[keyword] if args.lot else [],
                announcement_lots=[keyword] if args.announcement_lots else [],
                response_timeout=timeout,
            )
            if not batch["error"]:
                return batch
        except (RuntimeError, subprocess.TimeoutExpired, OSError, ValueError) as error:
            # subprocess.TimeoutExpired can contain the entire generated source in str(exc).
            message = f"Browser command timed out after {error.timeout}s" if isinstance(error, subprocess.TimeoutExpired) else str(error)
            batch = {"rows": [], "error": message}
        workers.stack.close()
        workers.session = None
        return batch

    failures = []
    batches = {}
    visited_by_query = {}
    seen = set()
    results = []

    def collect(batch):
        for row in batch:
            if inspect:
                match = lot_detail(row)
            elif args.all_status:
                match = radar_candidate(row)
            else:
                match = candidate(row, datetime.now(ALMATY))
            if not match:
                continue
            key = (match["announcement"], match.get("lot"))
            if key in seen:
                continue
            seen.add(key)
            results.append(match)
            if args.stream:
                print(json.dumps(match, ensure_ascii=False), flush=True)

    try:
        pending = lookups
        completed = set()
        with ThreadPoolExecutor(max_workers=min(args.jobs, len(lookups)), initializer=init_worker) as pool:
            for attempt, timeout in enumerate((25, 40, 60), 1):
                searches = {pool.submit(search_keyword, keyword, timeout,
                                        max(1, args.limit - len(batches.get(keyword, []))),
                                        visited_by_query.get(keyword, [])): keyword for keyword in pending}
                pending = []
                for search in as_completed(searches):
                    keyword = searches[search]
                    batch = search.result()
                    batches.setdefault(keyword, []).extend(batch["rows"])
                    if "visited" in batch:
                        visited_by_query[keyword] = batch["visited"]
                    if args.stream:
                        collect(batch["rows"])
                    if batch["error"]:
                        print(f"{keyword!r}: {batch['error'][:250]}", file=sys.stderr, flush=True)
                        if attempt < 3:
                            pending.append(keyword)
                        else:
                            failures.append(keyword)
                    else:
                        completed.add(keyword)
                        print(f"{keyword!r}: {len(batch['rows'])} results", file=sys.stderr, flush=True)
                if not pending:
                    break
                print(f"Retry round {attempt + 1}/3: {len(pending)} unsuccessful queries", file=sys.stderr, flush=True)
        if not args.stream:
            for keyword in lookups:
                collect(batches.get(keyword, []))
            if completed or results:
                print(json.dumps(results, ensure_ascii=False))
        print(f"Completed {len(completed)}/{len(lookups)} queries; {len(results)} unique results.", file=sys.stderr, flush=True)
        if failures:
            print(f"Incomplete search: {len(failures)} of {len(lookups)} queries failed.", file=sys.stderr)
            return 2 if completed or results else 1
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"Samruk-Kazyna search failed: {error}", file=sys.stderr)
        return 1
    finally:
        for stack in stacks:
            stack.close()


if __name__ == "__main__":
    sys.exit(main())
