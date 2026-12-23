"""Unit and CLI tests for EurasianTech-Tender integration in zakup CLI."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from platforms.eurasiantech import client as et  # noqa: E402
from zakup_core.errors import PartialSearchFailureError, PortalParseError  # noqa: E402

SAMPLE_PURCHASES_HTML = """
<!doctype html>
<html>
<body>
<div id="purchase_grid">
  <table>
    <thead>
      <tr>
        <th>Наименование объявления</th>
        <th>Общая сумма закупа, без НДС, тг</th>
        <th>Заказчик</th>
        <th>Дата начала, приема заявок</th>
        <th>Дата окончания, приема заявок</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td>
          <a href="/Purchase/Index/87350">№ 000073312 - ЗЦП<br/>Закуп реле</a>
        </td>
        <td>6 714 388.00</td>
        <td>АО Акмолинская Распределительная Электросетевая Компания</td>
        <td>22.12.2026 11:00:00</td>
        <td>30.12.2099 11:00:00</td>
      </tr>
      <tr>
        <td>
          <a href="/Purchase/Index/87193">№ 000073206 - ЗЦП<br/>Запасные части для автошины</a>
        </td>
        <td>665 300.00</td>
        <td>ТОО Атырау Жарык</td>
        <td>21.12.2026 12:00:00</td>
        <td>28.12.2099 08:00:00</td>
      </tr>
      <tr>
        <td>
          <a href="/Auction/Index/87001">№ 000073001 - Торги<br/>Трансформатор силовой</a>
        </td>
        <td>скрыто</td>
        <td>ТОО Согринская ТЭЦ</td>
        <td>17.12.2026 13:00:00</td>
        <td>20.12.2020 13:00:00</td>
      </tr>
    </tbody>
  </table>
</div>
<div class="pager">
  <div class="pagination-ssrs">
    <a href="/Home/Purchases?Filter.PageNumber=1&amp;Filter.PageSize=20">1</a>
    <a href="/Home/Purchases?Filter.PageNumber=2&amp;Filter.PageSize=20">2</a>
    <a href="/Home/Purchases?Filter.PageNumber=4&amp;Filter.PageSize=20">4</a>
  </div>
</div>
</body>
</html>
"""


class EurasiantechParserTests(unittest.TestCase):
    def test_search_url_builds_expected_params(self):
        url = et.search_url("реле", tab="active", page=2, page_size=50, sort=1, max_budget=5000000)
        self.assertTrue(url.startswith("https://eurasiantech-tender.kz/Home/Purchases?"))
        self.assertIn("Filter.FilterString=%D1%80%D0%B5%D0%BB%D0%B5", url)
        self.assertIn("Filter.PageNumber=2", url)
        self.assertIn("Filter.PageSize=50", url)
        self.assertIn("Filter.Total_max=5000000", url)

    def test_search_url_rejects_invalid_tab(self):
        with self.assertRaises(ValueError):
            et.search_url("реле", tab="unknown")

    def test_parse_amount_and_dates(self):
        self.assertEqual(et.parse_amount("6 714 388.00"), 6714388.0)
        self.assertEqual(et.parse_amount("1\xa0250,50"), 1250.5)
        self.assertIsNone(et.parse_amount("скрыто"))
        self.assertIsNone(et.parse_amount(""))
        self.assertEqual(et.parse_almaty_dt("22.12.2026 11:00:00"), "2026-12-22T11:00:00+05:00")
        self.assertIsNone(et.parse_almaty_dt("not-a-date"))

    def test_parse_listing_html_extracts_rows_and_max_page(self):
        items, max_page = et.parse_listing_html(SAMPLE_PURCHASES_HTML, tab="active")
        self.assertEqual(max_page, 4)
        self.assertEqual(len(items), 3)

        first = items[0]
        self.assertEqual(first["platform"], "eurasiantech")
        self.assertEqual(first["id"], "87350")
        self.assertEqual(first["announcement"], "000073312")
        self.assertEqual(first["method"], "ЗЦП")
        self.assertEqual(first["title"], "Закуп реле")
        self.assertEqual(first["budget_kzt"], 6714388.0)
        self.assertEqual(first["status"], "Опубликован")
        self.assertEqual(first["deadline_almaty"], "2099-12-30T11:00:00+05:00")
        self.assertEqual(first["url"], "https://eurasiantech-tender.kz/Purchase/Index/87350")

        third = items[2]
        self.assertEqual(third["id"], "87001")
        self.assertIsNone(third["budget_kzt"])
        self.assertEqual(third["url"], "https://eurasiantech-tender.kz/Auction/Index/87001")

    def test_headers_accept_html_not_json(self):
        self.assertIn("text/html", et.HEADERS["Accept"])
        self.assertNotIn("X-Requested-With", et.HEADERS)

    def test_parse_listing_html_rejects_page_without_grid(self):
        with self.assertRaises(PortalParseError):
            et.parse_listing_html("<html><body>Login required</body></html>", tab="active")

    def test_normalize_identifier_rejects_zeros_and_preserves_auction_kind(self):
        with self.assertRaises(ValueError):
            et._normalize_identifier("000")
        self.assertEqual(
            et._normalize_identifier("https://eurasiantech-tender.kz/Auction/Index/87001"),
            ("87001", "Auction"),
        )


class EurasiantechFindAndBriefTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmpdir.name)
        for folder in ("1_selecting", "3_lost", "1_giveup"):
            (self.workspace / folder).mkdir()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_find_lots_filters_expired_strict_budget_and_workspace(self):
        # Exclude 87193 via giveup.md inside a lot folder.
        lot_dir = self.workspace / "1_giveup" / "et-87193_tires"
        lot_dir.mkdir()
        (lot_dir / "giveup.md").write_text(
            "Declined https://eurasiantech-tender.kz/Purchase/Index/87193\n",
            encoding="utf-8",
        )
        out = io.StringIO()
        err = io.StringIO()
        with patch.object(et, "fetch_html", return_value=SAMPLE_PURCHASES_HTML):
            with redirect_stdout(out), redirect_stderr(err):
                et.find_lots(
                    keywords=["реле"],
                    limit=10,
                    workspace=self.workspace,
                    new_only=False,
                    max_budget=10_000_000,
                    strict=True,
                    per_keyword=False,
                    stream=False,
                    tab="active",
                )
        results = json.loads(out.getvalue())
        self.assertEqual([item["id"] for item in results], ["87350"])

    def test_find_lots_stream_and_partial_failure_raises_exit_2(self):
        def fake_open(keyword, tab="active", max_budget=None, page_size=100, max_pages=10):
            if keyword == "bad":
                raise URLError("network down")
            items, _ = et.parse_listing_html(SAMPLE_PURCHASES_HTML, tab=tab)
            return items

        out = io.StringIO()
        err = io.StringIO()
        with patch.object(et, "open_purchases", side_effect=fake_open):
            with redirect_stdout(out), redirect_stderr(err):
                with self.assertRaises(PartialSearchFailureError) as ctx:
                    et.find_lots(
                        keywords=["реле", "bad"],
                        limit=5,
                        workspace=self.workspace,
                        new_only=False,
                        max_budget=None,
                        strict=False,
                        per_keyword=True,
                        stream=True,
                        tab="active",
                    )
        self.assertEqual(ctx.exception.exit_code, 2)
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual({item["id"] for item in lines}, {"87193", "87350"})
        self.assertIn("Incomplete search: 1 of 2 queries failed.", err.getvalue())

    def test_brief_purchase_returns_summary_and_auth_metadata(self):
        out = io.StringIO()
        with patch.object(et, "fetch_html", return_value=SAMPLE_PURCHASES_HTML):
            with redirect_stdout(out):
                et.brief_purchase("000073312", tab="active")
        data = json.loads(out.getvalue())
        self.assertEqual(data["id"], "87350")
        self.assertTrue(data["found_in_public_listing"])
        self.assertTrue(data["auth_required"])
        self.assertIn("/Identity/Account/Login?ReturnUrl=%2FPurchase%2FIndex%2F87350", data["login_url"])

    def test_brief_purchase_accepts_full_url_when_not_in_public_listing(self):
        out = io.StringIO()
        with patch.object(et, "fetch_html", return_value="<html><body><div id='purchase_grid'><table><tbody></tbody></table></div></body></html>"):
            with redirect_stdout(out):
                et.brief_purchase("https://eurasiantech-tender.kz/Auction/Index/99999", tab="active")
        data = json.loads(out.getvalue())
        self.assertEqual(data["id"], "99999")
        self.assertEqual(data["url"], "https://eurasiantech-tender.kz/Auction/Index/99999")
        self.assertFalse(data["found_in_public_listing"])
        self.assertTrue(data["auth_required"])

    def test_tracked_eurasiantech_handles_none_and_ignores_gov_folders(self):
        self.assertEqual(et.tracked_eurasiantech(None, True), (set(), set()))
        (self.workspace / "3_lost" / "18047647-1_gov_tender").mkdir()
        (self.workspace / "3_lost" / "et-87350_relay").mkdir()
        lots, anns = et.tracked_eurasiantech(self.workspace, False)
        self.assertIn("87350", lots)
        self.assertNotIn("18047647", lots)


class ZakupCliSubprocessTests(unittest.TestCase):
    def setUp(self):
        self.zakup_bin = str(SCRIPTS_DIR / "zakup")

    def test_cli_search_platform_aliases(self):
        for alias in ("eurasiantech", "eurasiantech-tender", "et"):
            proc = subprocess.run(
                [self.zakup_bin, "search", "--platform", alias, "--tab", "archive", "реле"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("https://eurasiantech-tender.kz/Home/Arhiv?", proc.stdout)
            self.assertIn("Filter.FilterString=%D1%80%D0%B5%D0%BB%D0%B5", proc.stdout)

    def test_cli_search_default_gov_unchanged(self):
        proc = subprocess.run(
            [self.zakup_bin, "search", "сайт"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("https://zakup.gov.kz/home/lots?", proc.stdout)

    def test_cli_rejects_unknown_platform(self):
        proc = subprocess.run(
            [self.zakup_bin, "search", "--platform", "bogus", "реле"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("expected 'gov', 'samruk', or 'eurasiantech'", proc.stderr)

    def test_cli_rejects_tab_on_gov_and_unsupported_brief_flags_on_eurasiantech(self):
        proc1 = subprocess.run(
            [self.zakup_bin, "search", "--tab", "archive", "сайт"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(proc1.returncode, 0)
        self.assertIn("--tab is only supported with --platform eurasiantech", proc1.stderr)

        proc2 = subprocess.run(
            [self.zakup_bin, "brief", "--platform", "eurasiantech", "--text", "spec", "87350"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(proc2.returncode, 0)
        self.assertIn("not supported with --platform eurasiantech", proc2.stderr)


if __name__ == "__main__":
    unittest.main()
