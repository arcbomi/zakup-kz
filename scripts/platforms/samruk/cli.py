"""Standalone CLI for Samruk-Kazyna (zakup.sk.kz)."""

import argparse
import json
from pathlib import Path
import sys
from urllib.parse import urlencode

from platforms.samruk.records import ADVERT_FILTERS, ORIGIN
from platforms.samruk.search import run_search
from zakup_core.errors import (
    CliUsageError,
    PartialSearchFailureError,
    WorkspaceConfigError,
    ZakupArgumentParser,
    ZakupError,
    handle_cli_error,
)
from zakup_core.keywords import format_scan_docs_report, resolve_workspace_keywords, scan_docs
from zakup_core.workspace import (
    STATE_CHOICES,
    list_records,
    move_record,
    resolve_workspace,
    save_candidates,
)


def _save_discovered(root, row):
    saved = save_candidates(root, [row], summary=False)
    title = row.get("title")
    if row.get("lot_title") and row["lot_title"] != title:
        title = f"{title} — {row['lot_title']}"
    print(
        f"{row['announcement']} / {row['lot']} | {row.get('budget_kzt')} KZT | "
        f"{row.get('deadline_almaty')} | {title} | {row.get('url')}",
        flush=True,
    )
    if row.get("tru_code") or row.get("characteristics"):
        print(
            f"  TRU: {row.get('tru_code')} | quantity: {row.get('quantity')} | unit: {row.get('unit_price_kzt')} KZT | "
            f"{', '.join(row.get('characteristics') or [])}",
            flush=True,
        )
    return len(saved)


def _show_radar(row):
    status = row["status"]
    if row["status_label"] != status:
        status = f"{status} ({row['status_label']})"
    deadline = row["deadline"] or (
        f"Обсуждение до {row['discussion_deadline']}" if row["discussion_deadline"] else "—"
    )
    if row.get("acceptance_start"):
        deadline = f"Начало {row['acceptance_start']}; до {deadline}"
    print(
        f"{row['announcement']}\t{status}\t{row['amount_kzt']}\t{row['buyer'] or '—'}\t"
        f"{row['title']}\t{deadline}\t{row['url']}",
        flush=True,
    )


def build_parser():
    common = ZakupArgumentParser(add_help=False, platform="samruk")
    common.add_argument("--json", dest="json_output", action="store_true", help="output structured JSON")

    parser = ZakupArgumentParser(
        prog="zakup-samruk",
        description="Samruk-Kazyna (zakup.sk.kz) procurement CLI.",
        platform="samruk",
    )
    parser.add_argument("--json", dest="json_output", action="store_true", help="output structured JSON")
    commands = parser.add_subparsers(dest="command", required=True)

    search = commands.add_parser("search", parents=[common], help="print the Samruk-Kazyna lot search URL")
    search.add_argument("query", help="lot keyword or phrase")

    find = commands.add_parser("find", parents=[common], help="search open Samruk-Kazyna lots via Playwright")
    find.add_argument("keywords", nargs="*", help="search phrases")
    find.add_argument("--keywords", dest="keyword_sets", action="append", default=[], help="load keywords/<NAME>.yaml")
    find.add_argument("--workspace", type=Path, default=None)
    find.add_argument("--limit", type=int, default=20)
    find.add_argument("--jobs", type=int, choices=range(1, 4), default=2)
    find.add_argument("--stream", action="store_true")
    find.add_argument("--match", action="append", default=[])
    find.add_argument("--works-only", action="store_true")
    find.add_argument("--all-status", action="store_true")
    find.add_argument("--status", choices=ADVERT_FILTERS)
    find.add_argument("--details", action="store_true")
    find.add_argument("--announcement", action="append", type=int)
    find.add_argument("--no-filters", action="store_true", help="bypass keyword YAML filters: rules")

    discover = commands.add_parser("discover", parents=[common], help="search Samruk-Kazyna and save candidates to 1_selecting/")
    discover.add_argument("--workspace", type=Path, default=None)
    discover.add_argument("--keyword", action="append", default=[])
    discover.add_argument("--keywords", "--profile", dest="keyword_sets", action="append", default=[])
    discover.add_argument("--radar", action="store_true")
    discover.add_argument("--announcement", action="append", type=int)
    discover.add_argument("--status", choices=ADVERT_FILTERS)
    discover.add_argument("--details", action="store_true")
    discover.add_argument("--limit", type=int, default=25)
    discover.add_argument("--match", action="append", default=[])
    discover.add_argument("--jobs", type=int, choices=range(1, 4), default=2)
    discover.add_argument("--no-filters", action="store_true", help="bypass keyword YAML filters: rules")

    inspect_cmd = commands.add_parser("inspect", parents=[common], help="retrieve exact lot facts in any status")
    ids = inspect_cmd.add_mutually_exclusive_group(required=True)
    ids.add_argument("--lot", action="append", type=int, help="direct lot ID (repeatable)")
    ids.add_argument("--announcement", action="append", type=int, help="inspect lots within an announcement (repeatable)")
    inspect_cmd.add_argument("--match", action="append", default=[])
    inspect_cmd.add_argument("--jobs", type=int, choices=range(1, 4), default=2)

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
    scan.add_argument("path", type=Path)
    scan.add_argument("--keywords", dest="keyword_sets", action="append", default=[])
    scan.add_argument("--workspace", type=Path, default=None)

    return parser


def main(argv=None):
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    try:
        args = parser.parse_args(raw_argv)
        want_json = bool(getattr(args, "json_output", False)) or want_json
        if args.command == "search":
            params = urlencode({"tabs": "lot", "q": args.query, "adst": "PUBLISHED", "lst": "PUBLISHED", "page": 1})
            print(f"{ORIGIN}/#/ext?{params}")
            return 0
        if args.command == "find":
            if args.limit < 1:
                raise CliUsageError("--limit must be positive", platform="samruk")
            workspace = resolve_workspace(args.workspace, required=False)
            keywords = list(args.keywords)
            loaded_sets = []
            if args.keyword_sets:
                resolved_kw, loaded_sets = resolve_workspace_keywords(
                    workspace, platform="samruk", keyword_sets=args.keyword_sets
                )
                keywords = list(dict.fromkeys([*keywords, *resolved_kw]))
            if not keywords and not args.announcement:
                raise CliUsageError(
                    "Provide at least one keyword or --keywords SET (or --announcement with --all-status).",
                    platform="samruk",
                )
            _, rc = run_search(
                keywords=keywords,
                announcements=args.announcement,
                matches=args.match,
                jobs=args.jobs,
                limit=args.limit,
                stream=args.stream,
                status=args.status,
                details=args.details,
                works_only=args.works_only,
                all_status=args.all_status,
                keyword_sets=loaded_sets,
                no_filters=args.no_filters,
            )
            return rc
        if args.command == "discover":
            if args.limit < 1:
                raise CliUsageError("--limit must be positive", platform="samruk")
            workspace = resolve_workspace(args.workspace, required=not args.radar)
            loaded_sets = []
            if args.announcement:
                keywords = []
            elif args.keyword:
                keywords = list(dict.fromkeys(args.keyword))
            elif args.keyword_sets:
                keywords, loaded_sets = resolve_workspace_keywords(
                    workspace, platform="samruk", keyword_sets=args.keyword_sets
                )
            else:
                keywords, loaded_sets = resolve_workspace_keywords(workspace, platform="samruk")

            if args.radar:
                radar_count = 0

                def _on_radar(row):
                    nonlocal radar_count
                    radar_count += 1
                    _show_radar(row)

                try:
                    rows, rc = run_search(
                        keywords=keywords,
                        announcements=args.announcement,
                        jobs=args.jobs,
                        limit=args.limit,
                        stream=True,
                        status=args.status,
                        details=args.details,
                        all_status=True,
                        on_result=_on_radar,
                        keyword_sets=loaded_sets,
                        no_filters=args.no_filters,
                    )
                except PartialSearchFailureError:
                    print(f"Radar results: {radar_count}.", flush=True)
                    raise
                print(f"Radar results: {len(rows)}.", flush=True)
                return rc

            saved_count = 0
            received_count = 0

            def _on_row(row):
                nonlocal saved_count, received_count
                received_count += 1
                saved_count += _save_discovered(workspace, row)

            try:
                rows, rc = run_search(
                    keywords=keywords,
                    matches=args.match,
                    jobs=args.jobs,
                    limit=args.limit,
                    stream=True,
                    works_only=not (args.keyword or args.keyword_sets),
                    on_result=_on_row,
                    keyword_sets=loaded_sets,
                    no_filters=args.no_filters,
                )
            except PartialSearchFailureError:
                print(f"New candidates: {saved_count}. Results received: {received_count}.", flush=True)
                raise
            print(f"New candidates: {saved_count}. Results received: {len(rows)}.", flush=True)
            return rc
        if args.command == "inspect":
            if any(i < 1 for i in (args.lot or args.announcement)):
                raise CliUsageError("IDs must be positive", platform="samruk")
            if args.match and args.lot:
                raise CliUsageError("--match applies only to --announcement inspection", platform="samruk")
            rows, rc = run_search(
                lots=args.lot,
                announcement_lots=args.announcement,
                matches=args.match,
                jobs=args.jobs,
                stream=True,
            )
            print(f"Inspected {len(rows)} lots.", file=sys.stderr, flush=True)
            return rc
        if args.command == "list":
            workspace = resolve_workspace(args.workspace, required=True)
            records = list_records(workspace, args.state)
            if args.json_output:
                print(json.dumps([str(p) for p in records], ensure_ascii=False))
            else:
                for path in records:
                    print(path)
            return 0
        if args.command == "move":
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
            return 0
        if args.command == "scan-docs":
            workspace = resolve_workspace(args.workspace, required=False)
            report = scan_docs(args.path, args.keyword_sets or None, workspace=workspace)
            if args.json_output:
                print(json.dumps(report, ensure_ascii=False))
            else:
                print(format_scan_docs_report(report))
            return 0
        return 0
    except ZakupError as err:
        return handle_cli_error(err, as_json=want_json)
    except OSError as err:
        return handle_cli_error(WorkspaceConfigError(str(err), platform="samruk"), as_json=want_json)


if __name__ == "__main__":
    raise SystemExit(main())
