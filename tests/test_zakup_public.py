"""Unit tests for platforms.goszakup.public and platforms.goszakup.cli."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError
from zipfile import ZipFile

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from platforms.goszakup import cli as goszakup_cli  # noqa: E402
from platforms.goszakup import public as zp  # noqa: E402


def make_lot(
    lot_number="89635242-ЗЦП1 ",
    announcement_number="18104450-1 ",
    lot_id=991001,
    announcement_id=41860122,
    status_id=9,
):
    return {
        "id": lot_id,
        "announcement_id": announcement_id,
        "announcement_number": announcement_number,
        "lot_number": lot_number,
        "announcement_name_ru": "Услуги по разработке веб-сайта",
        "name_ru": "Разработка сайта",
        "name_kk": "Сайт әзірлеу",
        "customers": [{"name_ru": "ГКП на ПХВ Тест"}],
        "organization_name": "ГКП на ПХВ Тест",
        "delivery_addresses": [{"name_ru": "г. Алматы"}],
        "total_price": 1500000.0,
        "purchase_method_name": "Запрос ценовых предложений",
        "status": {"id": status_id, "is_active": True},
        "status_name": "Опубликован (прием ценовых предложений)",
        "offer_start_date": "2020-01-01T00:00:00+05:00",
        "offer_end_date": "2099-12-31T23:59:59+05:00",
        "results_publication_date": None,
    }


def make_zip_bytes(entries):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buf.getvalue()


class TrailingWhitespaceTests(unittest.TestCase):
    def test_resolve_lot_strips_trailing_whitespace(self):
        lot = make_lot(lot_number="89635242-ЗЦП1 ", announcement_number="18104450-1 ")
        with patch.object(zp, "public_json", return_value={"results": [lot], "next": None}):
            resolved = zp.resolve_lot(" 89635242-ЗЦП1 ", announcement=" 18104450-1 ")
        self.assertEqual(resolved["id"], lot["id"])

    def test_lot_summary_strips_lot_and_announcement(self):
        lot = make_lot(lot_number="89635242-ЗЦП1 ", announcement_number=" 18104450-1 ")
        summary = zp.lot_summary(lot)
        self.assertEqual(summary["lot"], "89635242-ЗЦП1")
        self.assertEqual(summary["announcement"], "18104450-1")

    def test_find_lots_excludes_trailing_space_lot_and_announcement(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "1_giveup" / "18104450-1_89635242-ЗЦП1").mkdir(parents=True)
            (ws / "3_lost" / "18104451-1_lost").mkdir(parents=True)
            lot_giveup = make_lot(lot_number="89635242-ЗЦП1 ", announcement_number="18104450-1 ", lot_id=1)
            lot_lost = make_lot(lot_number="89635243-ЗЦП1 ", announcement_number="18104451-1 ", lot_id=2)
            lot_open = make_lot(lot_number="89635244-ЗЦП1 ", announcement_number="18104452-1 ", lot_id=3)
            with patch.object(zp, "open_lots", return_value=[lot_giveup, lot_lost, lot_open]):
                out = io.StringIO()
                with redirect_stdout(out):
                    zp.find_lots(["сайт"], limit=5, workspace=ws, new_only=False, max_budget=None)
            results = json.loads(out.getvalue())
            self.assertEqual([item["lot"] for item in results], ["89635244-ЗЦП1"])
            self.assertEqual([item["announcement"] for item in results], ["18104452-1"])


class UnifiedDocumentsTests(unittest.TestCase):
    def test_group_name_classification_ru_and_kk(self):
        lot = make_lot(lot_id=501, announcement_id=41860122)
        groups = [
            {
                "group": {"id": 9991, "name": "Техническая спецификация"},
                "is_require_suppliers": False,
                "files": [
                    {"lot": {"id": 501}, "file": {"filename": "ts_ru.docx", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/10"}},
                    {"lot": {"id": 999}, "file": {"filename": "other_lot.docx", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/11"}},
                ],
            },
            {
                "group": {"id": 9992, "name_kk": "Техникалық ерекшелік"},
                "is_require_suppliers": False,
                "files": [
                    {"lot": None, "file": {"filename": "ts_kk.pdf", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/12"}},
                ],
            },
            {
                "group": {"id": 9993, "name": "Проект договора об электронных закупках"},
                "is_require_suppliers": False,
                "files": [
                    {"lot": None, "file": {"filename": "contract.docx", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/13"}},
                ],
            },
            {
                "group": {"id": 9994, "name_kk": "Шарт жобасы"},
                "is_require_suppliers": False,
                "files": [
                    {"lot": None, "file": {"filename": "contract_kk.docx", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/14"}},
                ],
            },
            {
                "group": {"id": 9995, "name": "Обеспечение заявки"},
                "is_require_suppliers": True,
                "files": [],
            },
        ]
        with patch.object(goszakup_cli, "public_json", return_value=groups):
            docs, bid_sec = goszakup_cli.unified_documents(lot)
        self.assertEqual([d["name"] for d in docs["spec"]], ["ts_ru.docx", "ts_kk.pdf"])
        self.assertEqual([d["name"] for d in docs["contract"]], ["contract.docx", "contract_kk.docx"])
        self.assertTrue(bid_sec)

    def test_group_id_fallback_for_1008_and_1015(self):
        lot = make_lot(lot_id=501, announcement_id=41860122)
        groups = [
            {
                "group": {"id": 1008, "name": ""},
                "is_require_suppliers": False,
                "files": [{"lot": None, "file": {"filename": "spec_1008.docx", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/20"}}],
            },
            {
                "group": {"id": 1015, "name": ""},
                "is_require_suppliers": False,
                "files": [{"lot": None, "file": {"filename": "spec_1015.docx", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/21"}}],
            },
            {
                "group": {"id": 1006, "name": ""},
                "is_require_suppliers": False,
                "files": [{"lot": None, "file": {"filename": "contract_1006.docx", "file_url": "https://v3bl.goszakup.gov.kz/files/download_file/1/22"}}],
            },
        ]
        with patch.object(goszakup_cli, "public_json", return_value=groups):
            docs, bid_sec = goszakup_cli.unified_documents(lot)
        self.assertEqual([d["name"] for d in docs["spec"]], ["spec_1008.docx", "spec_1015.docx"])
        self.assertEqual([d["name"] for d in docs["contract"]], ["contract_1006.docx"])
        self.assertIsNone(bid_sec)


class AttachmentHandlingTests(unittest.TestCase):
    def test_detect_extension_for_non_docx_formats(self):
        xlsx = make_zip_bytes({"xl/workbook.xml": "<workbook/>"})
        plain_zip = make_zip_bytes({"readme.txt": "hello"})
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        rtf = b"{\\rtf1\\ansi test}"
        self.assertEqual(goszakup_cli.detect_extension(xlsx, "estimate.xlsx"), ".xlsx")
        self.assertEqual(goszakup_cli.detect_extension(plain_zip, "bundle.zip"), ".zip")
        self.assertEqual(goszakup_cli.detect_extension(png, "diagram.png"), ".png")
        self.assertEqual(goszakup_cli.detect_extension(rtf, "notes.rtf"), ".rtf")

    def test_extract_text_rejects_non_docx_with_specific_value_error(self):
        xlsx = make_zip_bytes({"xl/workbook.xml": "<workbook/>"})
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
        with self.assertRaises(ValueError) as ctx_xlsx:
            goszakup_cli.extract_text(xlsx, "estimate.xlsx")
        self.assertIn(".xlsx", str(ctx_xlsx.exception))
        with self.assertRaises(ValueError) as ctx_png:
            goszakup_cli.extract_text(png, "scan.png")
        self.assertIn(".png", str(ctx_png.exception))

    def test_brief_lot_save_dir_handles_non_docx_without_crashing(self):
        lot = make_lot()
        docx = make_zip_bytes({
            "word/document.xml": (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Spec text</w:t></w:r></w:p></w:body></w:document>"
            )
        })
        xlsx = make_zip_bytes({"xl/workbook.xml": "<workbook/>"})
        docs = {
            "spec": [
                {"name": "spec.docx", "url": "https://v3bl.goszakup.gov.kz/files/download_file/1/1"},
                {"name": "prices.xlsx", "url": "https://v3bl.goszakup.gov.kz/files/download_file/1/2"},
            ],
            "contract": [],
        }
        payloads = {
            "https://v3bl.goszakup.gov.kz/files/download_file/1/1": docx,
            "https://v3bl.goszakup.gov.kz/files/download_file/1/2": xlsx,
        }
        with tempfile.TemporaryDirectory() as tmp:
            save_dir = Path(tmp) / "docs"
            out = io.StringIO()
            with patch.object(goszakup_cli, "resolve_lot", return_value=lot), \
                 patch.object(goszakup_cli, "tender_documents", return_value=(docs, False)), \
                 patch.object(goszakup_cli, "document_bytes", side_effect=lambda d: payloads[d["url"]]), \
                 redirect_stdout(out):
                goszakup_cli.brief_lot("89635242-ЗЦП1", "spec", save_dir=save_dir)
            result = json.loads(out.getvalue())
            saved_spec = result["saved"]["spec"]
            self.assertEqual(len(saved_spec), 2)
            self.assertTrue((save_dir / "spec.docx").is_file())
            self.assertEqual((save_dir / "spec.txt").read_text(encoding="utf-8"), "Spec text")
            self.assertTrue((save_dir / "spec_2.xlsx").is_file())
            self.assertIn("extract_error", saved_spec[1])
            self.assertIn(".xlsx", saved_spec[1]["extract_error"])


class WorkspaceAndLegacyPolicyTests(unittest.TestCase):
    def test_procurement_workspace_detects_marker_or_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "1_selecting").mkdir()
            nested = root / "nested" / "sub"
            nested.mkdir(parents=True)
            with patch.object(Path, "cwd", return_value=nested):
                self.assertEqual(zp.procurement_workspace(), root.resolve())

        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            fake_home = Path(tmp) / "home"
            fake_home.mkdir()
            with patch.object(Path, "cwd", return_value=empty), \
                 patch.object(Path, "home", return_value=fake_home):
                self.assertIsNone(zp.procurement_workspace())

    def test_no_legacy_procurement_gov_kz_in_scripts(self):
        for script in SCRIPTS_DIR.rglob("*"):
            if script.is_file() and "__pycache__" not in script.parts:
                content = script.read_text(encoding="utf-8", errors="ignore")
                self.assertNotIn("procurement.gov.kz", content, f"Legacy host found in {script}")

    def test_document_bytes_rejects_procurement_gov_kz(self):
        with self.assertRaises(ValueError) as ctx:
            goszakup_cli.document_bytes({"name": "a.docx", "url": "https://procurement.gov.kz/files/download_file/1/2"})
        self.assertIn("procurement.gov.kz", str(ctx.exception))

    def test_document_bytes_rejects_legacy_portal_pages(self):
        for bad_url in (
            "https://v3bl.goszakup.gov.kz/ru/announce/index/123",
            "https://goszakup.gov.kz/ru/search/lots",
            "https://old.goszakup.gov.kz/ru/announce/index/123",
        ):
            with self.assertRaises(ValueError):
                goszakup_cli.document_bytes({"name": "a.html", "url": bad_url})


class PruneSelectingTests(unittest.TestCase):
    NOW = datetime(2026, 4, 20, 12, 0, 0, tzinfo=zp.ALMATY)

    def test_prune_moves_expired_lot_and_writes_giveup_note_inside_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sel = ws / "1_selecting" / "18104450-1_site"
            sel.mkdir(parents=True)
            (sel / "notes.md").write_text("Lot 89635242-ЗЦП1\n", encoding="utf-8")
            (ws / "1_selecting" / ".gitkeep").write_text("", encoding="utf-8")

            expired_lot = make_lot(
                lot_number="89635242-ЗЦП1",
                announcement_number="18104450-1",
                status_id=9,
            )
            expired_lot["offer_end_date"] = "2026-04-19T18:00:00+05:00"
            expired_lot["status_name"] = "Закупка не состоялась"

            report = zp.prune_selecting(
                ws, now=self.NOW, fetcher=lambda _path: {"results": [expired_lot]}
            )
            self.assertEqual(len(report["moved"]), 1)
            self.assertEqual(report["kept"], [])
            self.assertEqual(report["errors"], [])
            self.assertFalse(sel.exists())
            moved_dir = ws / "1_giveup" / "18104450-1_site"
            self.assertTrue(moved_dir.is_dir())
            self.assertTrue((ws / "1_selecting" / ".gitkeep").is_file())
            # Folder-only enforcement: NO loose 18104450-1.md in 1_giveup/
            self.assertFalse((ws / "1_giveup" / "18104450-1.md").exists())
            note = moved_dir / "giveup.md"
            self.assertTrue(note.is_file())
            note_text = note.read_text(encoding="utf-8")
            self.assertIn("auto-moved from `1_selecting/` to `1_giveup/`", note_text)
            self.assertIn("expired: bid deadline passed", note_text)
            self.assertIn("89635242-ЗЦП1", note_text)

    def test_prune_moves_invalid_status_lot_and_appends_history_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sel = ws / "1_selecting" / "18104451-1_closed"
            sel.mkdir(parents=True)
            (sel / "history.jsonl").write_text(
                json.dumps({"at": "2026-04-18T10:00:00+05:00", "from": "new", "to": "1_selecting"}) + "\n",
                encoding="utf-8",
            )

            closed_lot = make_lot(
                lot_number="89635243-ЗЦП1",
                announcement_number="18104451-1",
                status_id=14,
            )
            closed_lot["status_name"] = "Отменен"
            closed_lot["offer_end_date"] = "2026-04-25T18:00:00+05:00"

            report = zp.prune_selecting(
                ws, now=self.NOW, fetcher=lambda _path: {"results": [closed_lot]}
            )
            self.assertEqual(len(report["moved"]), 1)
            self.assertIn("invalid: status is Отменен", report["moved"][0]["reason"])
            dest = ws / "1_giveup" / "18104451-1_closed"
            self.assertTrue(dest.is_dir())
            self.assertFalse((ws / "1_giveup" / "18104451-1.md").exists())
            self.assertTrue((dest / "giveup.md").is_file())
            lines = (dest / "history.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            entry = json.loads(lines[1])
            self.assertEqual(entry["from"], "1_selecting")
            self.assertEqual(entry["to"], "1_giveup")
            self.assertIn("Отменен", entry["evidence"])

    def test_prune_moves_not_found_lot(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sel = ws / "1_selecting" / "18104452-1_missing"
            sel.mkdir(parents=True)

            report = zp.prune_selecting(
                ws, now=self.NOW, fetcher=lambda _path: {"results": []}
            )
            self.assertEqual(len(report["moved"]), 1)
            self.assertEqual(report["moved"][0]["reason"], "invalid: not found on zakup.gov.kz")
            dest = ws / "1_giveup" / "18104452-1_missing"
            self.assertTrue(dest.is_dir())
            self.assertFalse((ws / "1_giveup" / "18104452-1.md").exists())
            note = dest / "giveup.md"
            self.assertTrue(note.is_file())
            self.assertIn("not found on zakup.gov.kz", note.read_text(encoding="utf-8"))

    def test_prune_keeps_active_unexpired_lot(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sel = ws / "1_selecting" / "18104453-1_open"
            sel.mkdir(parents=True)

            open_lot = make_lot(
                lot_number="89635244-ЗЦП1",
                announcement_number="18104453-1",
                status_id=9,
            )
            open_lot["offer_end_date"] = "2026-04-25T18:00:00+05:00"

            report = zp.prune_selecting(
                ws, now=self.NOW, fetcher=lambda _path: {"results": [open_lot]}
            )
            self.assertEqual(report["moved"], [])
            self.assertEqual(len(report["kept"]), 1)
            self.assertEqual(report["kept"][0]["announcement"], "18104453-1")
            self.assertTrue(sel.is_dir())
            self.assertFalse((ws / "1_giveup").exists())

    def test_prune_does_not_move_on_network_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sel = ws / "1_selecting" / "18104454-1_flaky"
            sel.mkdir(parents=True)

            def failing_fetcher(_path):
                raise URLError("temporary network outage")

            report = zp.prune_selecting(ws, now=self.NOW, fetcher=failing_fetcher)
            self.assertEqual(report["moved"], [])
            self.assertEqual(report["kept"], [])
            self.assertEqual(len(report["errors"]), 1)
            self.assertIn("temporary network outage", report["errors"][0]["reason"])
            self.assertTrue(sel.is_dir())

    def test_prune_respects_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sel = ws / "1_selecting" / "18104455-1_expired"
            sel.mkdir(parents=True)

            expired_lot = make_lot(
                lot_number="89635245-ЗЦП1",
                announcement_number="18104455-1",
                status_id=9,
            )
            expired_lot["offer_end_date"] = "2026-04-10T18:00:00+05:00"

            report = zp.prune_selecting(
                ws, now=self.NOW, dry_run=True, fetcher=lambda _path: {"results": [expired_lot]}
            )
            self.assertTrue(report["dry_run"])
            self.assertEqual(len(report["moved"]), 1)
            self.assertTrue(sel.is_dir())
            self.assertFalse((ws / "1_giveup").exists())

    def test_tracked_lots_skips_giveup_subdirectories(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "1_giveup" / "18104460-1_89635250-ЗЦП1_archived").mkdir(parents=True)
            (ws / "1_giveup" / "18104461-2_other").mkdir(parents=True)

            lots, anns = zp.tracked_lots(ws, include_selecting=False)
            self.assertIn("89635250-ЗЦП1", lots)
            self.assertIn("18104460-1", anns)
            self.assertIn("18104461-2", anns)

    def test_cli_find_auto_prunes_unless_no_prune(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "1_selecting").mkdir()
            fake_report = {
                "moved": [{
                    "announcement": "18104450-1",
                    "lot": "89635242-ЗЦП1",
                    "dir": str(ws / "1_selecting" / "18104450-1_site"),
                    "dest": str(ws / "1_giveup" / "18104450-1_site"),
                    "reason": "expired: bid deadline passed (2026-04-19T18:00:00+05:00)",
                    "status": "Закупка не состоялась",
                    "deadline_almaty": "2026-04-19T18:00:00+05:00",
                }],
                "kept": [],
                "errors": [],
                "dry_run": False,
            }

            stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
            with patch.object(goszakup_cli, "prune_selecting", return_value=fake_report) as mock_prune, \
                 patch.object(goszakup_cli, "find_lots") as mock_find, \
                 redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = goszakup_cli.main(["find", "--workspace", str(ws), "сайт"])
            self.assertEqual(rc, 0)
            mock_prune.assert_called_once_with(ws.resolve())
            mock_find.assert_called_once()
            self.assertEqual(stdout_buf.getvalue(), "")
            self.assertIn("Auto-moved 1_selecting/18104450-1_site -> 1_giveup/18104450-1_site", stderr_buf.getvalue())

            with patch.object(goszakup_cli, "prune_selecting") as mock_prune_skip, \
                 patch.object(goszakup_cli, "find_lots") as mock_find_skip:
                rc = goszakup_cli.main(["find", "--workspace", str(ws), "--no-prune", "сайт"])
            self.assertEqual(rc, 0)
            mock_prune_skip.assert_not_called()
            mock_find_skip.assert_called_once()

    def test_cli_prune_subcommand_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "1_selecting").mkdir()
            fake_report = {"moved": [], "kept": [], "errors": [], "dry_run": True}
            stdout_buf = io.StringIO()
            with patch.object(goszakup_cli, "prune_selecting", return_value=fake_report) as mock_prune, \
                 redirect_stdout(stdout_buf):
                rc = goszakup_cli.main(["prune", "--workspace", str(ws), "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            mock_prune.assert_called_once_with(ws.resolve(), dry_run=True)
            self.assertEqual(json.loads(stdout_buf.getvalue()), fake_report)


class KeywordFiltersAndBenchmarkTests(unittest.TestCase):
    def test_find_lots_applies_keyword_filters_and_respects_no_filters(self):
        from zakup_core.keywords import KeywordSet

        ks = KeywordSet(
            id="web",
            name="Web",
            filters={"max_budget": 2000000, "exclude_customers": ["Исключенный"]},
        )
        lot_ok = make_lot(lot_number="89635251-ЗЦП1", announcement_number="18104471-1", lot_id=101)
        lot_ok["total_price"] = 1500000.0
        lot_over = make_lot(lot_number="89635252-ЗЦП1", announcement_number="18104472-1", lot_id=102)
        lot_over["total_price"] = 5000000.0
        lot_excl = make_lot(lot_number="89635253-ЗЦП1", announcement_number="18104473-1", lot_id=103)
        lot_excl["customers"] = [{"name_ru": "ТОО Исключенный Заказчик"}]

        out, err = io.StringIO(), io.StringIO()
        with patch.object(zp, "open_lots", return_value=[lot_ok, lot_over, lot_excl]), \
             redirect_stdout(out), redirect_stderr(err):
            zp.find_lots(["сайт"], 10, None, False, None, keyword_sets=[ks], no_filters=False)
        rows = json.loads(out.getvalue())
        self.assertEqual([r["lot"] for r in rows], ["89635251-ЗЦП1"])
        self.assertIn("Filtered out 2 lot(s)", err.getvalue())

        # --no-filters bypasses YAML filters
        out2, err2 = io.StringIO(), io.StringIO()
        with patch.object(zp, "open_lots", return_value=[lot_ok, lot_over, lot_excl]), \
             redirect_stdout(out2), redirect_stderr(err2):
            zp.find_lots(["сайт"], 10, None, False, None, keyword_sets=[ks], no_filters=True)
        rows2 = json.loads(out2.getvalue())
        self.assertEqual(len(rows2), 3)
        self.assertNotIn("Filtered out", err2.getvalue())

    def test_benchmark_lots_computes_discounts_and_top_winners(self):
        active_lot = make_lot(lot_number="89635260-ЗЦП1", announcement_number="18104480-1", lot_id=200, status_id=9)
        won1 = make_lot(lot_number="89635261-ЗЦП1", announcement_number="18104481-1", lot_id=201, announcement_id=501, status_id=12)
        won1["status"] = {"id": 12, "is_active": False}
        won1["status_name"] = "Закупка состоялась"
        won1["total_price"] = 1000000.0
        won1["contract_sum"] = 800000.0  # 20% discount

        won2 = make_lot(lot_number="89635262-ЗЦП1", announcement_number="18104482-1", lot_id=202, announcement_id=502, status_id=12)
        won2["status"] = {"id": 12, "is_active": False}
        won2["status_name"] = "Договор заключен"
        won2["total_price"] = 2000000.0
        won2["contract_sum"] = 1800000.0  # 10% discount

        won3 = make_lot(lot_number="89635263-ЗЦП1", announcement_number="18104483-1", lot_id=203, announcement_id=503, status_id=12)
        won3["status"] = {"id": 12, "is_active": False}
        won3["status_name"] = "Закупка состоялась"
        won3["total_price"] = 1000000.0
        won3["contract_sum"] = 700000.0  # 30% discount

        def fake_fetcher(path):
            if path.startswith("lots/?"):
                return {"results": [active_lot, won1, won2, won3], "next": None}
            if path == "announcements/501/winners/":
                return {"result": [{"lot": {"id": 201}, "main_winner": {"name_ru": "ТОО Альфа", "bin": "123456789012"}}]}
            if path == "announcements/502/winners/":
                return {"result": [{"lot": {"id": 202}, "main_winner": {"name_ru": "ТОО Альфа", "bin": "123456789012"}}]}
            if path == "announcements/503/winners/":
                return {"result": [{"lot": {"id": 203}, "main_winner": {"name_ru": "ТОО Бета", "bin": "987654321098"}}]}
            return []

        report = zp.benchmark_lots(tru="620230.000.000003", limit=20, fetcher=fake_fetcher)
        self.assertEqual(report["count_total"], 3)
        self.assertEqual(report["count_with_awarded"], 3)
        self.assertEqual(report["discount_stats"]["min_pct"], 10.0)
        self.assertEqual(report["discount_stats"]["median_pct"], 20.0)
        self.assertEqual(report["discount_stats"]["mean_pct"], 20.0)
        self.assertEqual(report["discount_stats"]["max_pct"], 30.0)
        self.assertEqual(report["top_winners"][0]["supplier"], "ТОО Альфа")
        self.assertEqual(report["top_winners"][0]["wins"], 2)
        self.assertEqual(report["top_winners"][1]["supplier"], "ТОО Бета")
        self.assertEqual(report["notes"], [])

    def test_benchmark_lots_graceful_when_public_api_omits_winner_and_awarded(self):
        closed_lot = make_lot(lot_number="89635264-ЗЦП1", announcement_number="18104484-1", lot_id=204, announcement_id=504, status_id=12)
        closed_lot["status"] = {"id": 12, "is_active": False}
        closed_lot["status_name"] = "Закупка состоялась"

        def fake_fetcher(path):
            if path.startswith("lots/?"):
                return {"results": [closed_lot], "next": None}
            return {"result": []} if "winners" in path else []

        report = zp.benchmark_lots(query="сайт", limit=10, fetcher=fake_fetcher)
        self.assertEqual(report["count_total"], 1)
        self.assertEqual(report["count_with_awarded"], 0)
        self.assertIsNone(report["discount_stats"]["median_pct"])
        self.assertEqual(report["top_winners"], [])
        self.assertTrue(any("winner" in n.lower() for n in report["notes"]))
        self.assertTrue(any("awarded" in n.lower() for n in report["notes"]))

    def test_cli_benchmark_subcommand_json(self):
        fake_report = {
            "platform": "goszakup",
            "tru": "620230.000.000003",
            "query": None,
            "limit": 10,
            "count_total": 1,
            "count_with_awarded": 1,
            "discount_stats": {"min_pct": 15.0, "median_pct": 15.0, "mean_pct": 15.0, "max_pct": 15.0},
            "planned_amount_stats": {"median_kzt": 1000000.0, "mean_kzt": 1000000.0},
            "top_winners": [{"supplier": "ТОО Тест", "wins": 1, "bin": None}],
            "notes": [],
            "lots": [],
        }
        out = io.StringIO()
        with patch.object(goszakup_cli, "benchmark_lots", return_value=fake_report) as mock_bench, \
             redirect_stdout(out):
            rc = goszakup_cli.main(["benchmark", "--tru", "620230.000.000003", "--limit", "10", "--json"])
        self.assertEqual(rc, 0)
        mock_bench.assert_called_once_with(tru="620230.000.000003", query=None, limit=10)
        self.assertEqual(json.loads(out.getvalue())["discount_stats"]["median_pct"], 15.0)

    def test_naive_iso_timestamps_handled_in_lot_summary_and_find_lots(self):
        lot = {
            "id": 9901,
            "announcement_id": 19901,
            "announcement_number": "19901-1",
            "lot_number": "9901-ЗЦП1",
            "announcement_name_ru": "Разработка сайта",
            "name_ru": "Сайт",
            "customers": [{"name_ru": "ГУ Тест"}],
            "organization_name": "ГУ Тест",
            "delivery_addresses": [{"name_ru": "г. Алматы"}],
            "total_price": 500000.0,
            "purchase_method_name": "ЗЦП",
            "status_name": "Опубликован (прием заявок)",
            "status": {"id": 9, "is_active": True},
            "offer_start_date": "2020-01-01T09:00:00",
            "offer_end_date": "2099-12-31T18:00:00",
        }
        summary = zp.lot_summary(lot)
        self.assertEqual(summary["deadline_almaty"], "2099-12-31T18:00:00+05:00")

        out = io.StringIO()
        with patch.object(zp, "open_lots", return_value=[lot]), \
             redirect_stdout(out), \
             redirect_stderr(io.StringIO()):
            zp.find_lots(["сайт"], 5, None, False, None)
        rows = json.loads(out.getvalue())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["deadline_almaty"], "2099-12-31T18:00:00+05:00")

    def test_benchmark_excludes_kazakh_failed_and_canceled_statuses(self):
        failed_kk = {
            "status": {"id": 15, "is_active": False, "name_kk": "Сатып алу өтпеді"},
            "status_name": "Өтпеді",
            "results_publication_date": "2026-03-01T10:00:00+05:00",
        }
        canceled_kk = {
            "status": {"id": 16, "is_active": False, "name_kk": "Күші жойылды"},
            "status_name": "",
            "results_publication_date": "2026-03-01T10:00:00+05:00",
        }
        awarded = {
            "status": {"id": 14, "is_active": False, "name_ru": "Закупка состоялась"},
            "status_name": "Закупка состоялась",
        }
        self.assertFalse(zp._is_completed_or_awarded(failed_kk))
        self.assertFalse(zp._is_completed_or_awarded(canceled_kk))
        self.assertTrue(zp._is_completed_or_awarded(awarded))


if __name__ == "__main__":
    unittest.main()
