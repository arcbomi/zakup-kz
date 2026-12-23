"""Search and inspect public Samruk-Kazyna procurement."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from datetime import datetime
import json
import subprocess
import sys
from threading import local

from platforms.samruk.browser import browser_search, browser_session
from platforms.samruk.records import ADVERT_FILTERS, ALMATY, candidate, lot_detail, radar_candidate
from zakup_core.errors import (
    BrowserUnavailableError,
    NetworkError,
    NetworkTimeoutError,
    PartialSearchFailureError,
    ZakupArgumentParser,
    ZakupError,
    handle_cli_error,
)
from zakup_core.keywords import apply_keyword_filters, format_filter_summary


def run_search(
    *,
    keywords=(),
    announcements=None,
    lots=None,
    announcement_lots=None,
    matches=(),
    jobs=2,
    limit=20,
    stream=False,
    status=None,
    details=False,
    works_only=False,
    all_status=False,
    on_result=None,
    keyword_sets=None,
    no_filters=False,
):
    """Execute bounded Samruk-Kazyna SPA search with retry rounds and partial row survival.

    Returns (results, returncode) where returncode is 0 (all ok), 2 (partial failure), or 1 (all failed).
    """
    inspect = bool(lots or announcement_lots)
    clean_keywords = list(dict.fromkeys(k.strip() for k in keywords if k.strip()))
    ids = announcements or lots or announcement_lots
    lookups = list(dict.fromkeys(ids or clean_keywords))
    workers = local()
    stacks = []

    def init_worker():
        workers.stack = ExitStack()
        workers.session = None
        stacks.append(workers.stack)

    def search_keyword(keyword, timeout, remaining_limit, visited):
        print(f"Searching {keyword!r} (timeout {timeout}s)", file=sys.stderr, flush=True)
        opening_session = False
        try:
            if workers.session is None:
                opening_session = True
                workers.session = workers.stack.enter_context(browser_session())
                opening_session = False
            batch = browser_search(
                workers.session,
                keywords=[] if ids else [keyword],
                limit=remaining_limit,
                skip_ids=visited,
                all_status=all_status,
                works_only=works_only,
                radar_status=status,
                details=details,
                matches=matches,
                announcements=[keyword] if announcements else [],
                lots=[keyword] if lots else [],
                announcement_lots=[keyword] if announcement_lots else [],
                response_timeout=timeout,
            )
            if not batch["error"]:
                return batch
            err_msg = str(batch["error"])
            if "timeout" in err_msg.lower() or "timed out" in err_msg.lower():
                batch["error_obj"] = NetworkTimeoutError(err_msg, platform="samruk")
            else:
                batch["error_obj"] = NetworkError(err_msg, platform="samruk")
        except ZakupError as error:
            batch = {"rows": [], "error": error.message, "error_obj": error}
        except subprocess.TimeoutExpired as error:
            message = f"Browser command timed out after {error.timeout}s"
            batch = {
                "rows": [],
                "error": message,
                "error_obj": NetworkTimeoutError(message, platform="samruk"),
            }
        except (RuntimeError, OSError, ValueError) as error:
            message = str(error)
            error_obj = (
                BrowserUnavailableError(message, platform="samruk")
                if opening_session
                else NetworkError(message, platform="samruk")
            )
            batch = {"rows": [], "error": message, "error_obj": error_obj}
        workers.stack.close()
        workers.session = None
        return batch

    failures = []
    failure_errors = []
    batches = {}
    visited_by_query = {}
    seen = set()
    results = []
    active_sets = [] if no_filters else list(keyword_sets or ())
    filtered_out = []

    def collect(batch):
        now_dt = datetime.now(ALMATY)
        for row in batch:
            if inspect:
                match = lot_detail(row)
            elif all_status:
                match = radar_candidate(row)
            else:
                match = candidate(row, now_dt)
            if not match:
                continue
            key = (match["announcement"], match.get("lot"))
            if key in seen:
                continue
            seen.add(key)
            if active_sets and not inspect:
                _, dropped = apply_keyword_filters([match], active_sets, now=now_dt)
                if dropped:
                    filtered_out.extend(dropped)
                    continue
            results.append(match)
            if on_result is not None:
                on_result(match)
            elif stream:
                print(json.dumps(match, ensure_ascii=False), flush=True)

    try:
        pending = lookups
        completed = set()
        with ThreadPoolExecutor(max_workers=min(jobs, len(lookups)), initializer=init_worker) as pool:
            for attempt, timeout in enumerate((25, 40, 60), 1):
                searches = {
                    pool.submit(
                        search_keyword,
                        keyword,
                        timeout,
                        max(1, limit - len(batches.get(keyword, []))),
                        visited_by_query.get(keyword, []),
                    ): keyword
                    for keyword in pending
                }
                pending = []
                for search in as_completed(searches):
                    keyword = searches[search]
                    batch = search.result()
                    batches.setdefault(keyword, []).extend(batch["rows"])
                    if "visited" in batch:
                        visited_by_query[keyword] = batch["visited"]
                    if stream or on_result is not None:
                        collect(batch["rows"])
                    if batch["error"]:
                        print(f"{keyword!r}: {batch['error'][:250]}", file=sys.stderr, flush=True)
                        if attempt < 3:
                            pending.append(keyword)
                        else:
                            failures.append(keyword)
                            if batch.get("error_obj") is not None:
                                failure_errors.append(batch["error_obj"])
                    else:
                        completed.add(keyword)
                        print(f"{keyword!r}: {len(batch['rows'])} results", file=sys.stderr, flush=True)
                if not pending:
                    break
                print(f"Retry round {attempt + 1}/3: {len(pending)} unsuccessful queries", file=sys.stderr, flush=True)
        if not stream and on_result is None:
            for keyword in lookups:
                collect(batches.get(keyword, []))
            if completed or results:
                print(json.dumps(results, ensure_ascii=False))
        if filtered_out:
            print(format_filter_summary(filtered_out), file=sys.stderr, flush=True)
        print(
            f"Completed {len(completed)}/{len(lookups)} queries; {len(results)} unique results.",
            file=sys.stderr,
            flush=True,
        )
        if failures:
            if completed or results:
                raise PartialSearchFailureError(
                    f"Incomplete search: {len(failures)} of {len(lookups)} queries failed.",
                    platform="samruk",
                    details={"failed": len(failures), "total": len(lookups), "failed_queries": list(failures)},
                )
            if failure_errors:
                raise failure_errors[0]
            raise NetworkError(
                f"Samruk-Kazyna search failed: {len(failures)} of {len(lookups)} queries failed.",
                platform="samruk",
                details={"failed": len(failures), "total": len(lookups), "failed_queries": list(failures)},
            )
        return results, 0
    except ZakupError:
        raise
    except subprocess.TimeoutExpired as error:
        raise NetworkTimeoutError(
            f"Samruk-Kazyna browser command timed out after {error.timeout}s",
            platform="samruk",
        ) from error
    except (OSError, ValueError, RuntimeError) as error:
        raise NetworkError(f"Samruk-Kazyna search failed: {error}", platform="samruk") from error
    finally:
        for stack in stacks:
            stack.close()


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    parser = ZakupArgumentParser(description=__doc__, platform="samruk")
    parser.add_argument("--json", dest="json_output", action="store_true", help="output structured JSON")
    parser.add_argument("keywords", nargs="*", help="Search phrases (quote multi-word phrases)")
    parser.add_argument("--announcement", action="append", type=int, help="radar: look up a known announcement ID directly")
    parser.add_argument("--lot", action="append", type=int, help="inspect a known lot in any status")
    parser.add_argument("--announcement-lots", action="append", type=int, help="inspect lots in a known announcement")
    parser.add_argument("--match", action="append", default=[], help="match any technical phrase/model/TRU in detail")
    parser.add_argument("--jobs", type=int, default=2, choices=range(1, 4), help="concurrent keyword searches (default: 2)")
    parser.add_argument("--limit", type=int, default=20, help="maximum results per keyword")
    parser.add_argument("--stream", action="store_true", help="emit each unique result as JSON Lines")
    parser.add_argument("--status", choices=ADVERT_FILTERS, help="radar: filter by official advert status selector")
    parser.add_argument("--details", action="store_true", help="radar: load buyer and discussion dates from each advert")
    parser.add_argument("--works-only", action="store_true", help="restrict search to works procurement")
    parser.add_argument("--all-status", action="store_true", help="radar mode: list announcements in ANY status")
    try:
        args = parser.parse_args(raw_argv)
        want_json = bool(getattr(args, "json_output", False)) or want_json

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

        _, returncode = run_search(
            keywords=keywords,
            announcements=args.announcement,
            lots=args.lot,
            announcement_lots=args.announcement_lots,
            matches=args.match,
            jobs=args.jobs,
            limit=args.limit,
            stream=args.stream,
            status=args.status,
            details=args.details,
            works_only=args.works_only,
            all_status=args.all_status,
        )
        return returncode
    except ZakupError as err:
        return handle_cli_error(err, as_json=want_json)


if __name__ == "__main__":
    sys.exit(main())
