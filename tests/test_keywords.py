"""Unit tests for zakup_core.keywords YAML loading, filters, OCR, key fields, and learn."""
from datetime import datetime
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from zakup_core import errors as err_mod  # noqa: E402
from zakup_core import keywords as kw_mod  # noqa: E402
from zakup_core.workspace import ALMATY  # noqa: E402

SAMPLE_YAML = """
id: relay-protection
name: Relay Protection & Microprocessor Terminals
platforms:
  - goszakup
  - samruk
  - eurasiantech
tru_codes:
  - "271231.900.000012"
search_terms:
  ru:
    - реле защиты
    - микропроцессорный терминал
  kk:
    - қорғаныс релесі
tech_doc_terms:
  must_any:
    - МПЗ
    - РЗА
    - БМРЗ
  boost:
    - IEC 61850
    - Modbus
  exclude:
    - строительно-монтажные работы
    - категория лицензии I
filters:
  max_budget: 25000000
research_meta:
  owner: team
"""


def make_docx_bytes(text):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>",
        )
    return buf.getvalue()


class KeywordsTests(unittest.TestCase):
    def test_simple_yaml_fallback_parses_full_schema(self):
        parsed = kw_mod._simple_yaml_load(SAMPLE_YAML)
        self.assertEqual(parsed["id"], "relay-protection")
        self.assertEqual(parsed["platforms"], ["goszakup", "samruk", "eurasiantech"])
        self.assertEqual(parsed["search_terms"]["ru"], ["реле защиты", "микропроцессорный терминал"])
        self.assertEqual(parsed["tech_doc_terms"]["must_any"], ["МПЗ", "РЗА", "БМРЗ"])
        self.assertEqual(parsed["filters"]["max_budget"], 25000000)

    def test_load_keyword_set_and_selecting_md_linking(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keywords").mkdir()
            (root / "keywords" / "relay-protection.yaml").write_text(SAMPLE_YAML, encoding="utf-8")

            gov = root / "goszakup"
            (gov / "1_selecting").mkdir(parents=True)
            (gov / "1_selecting" / "selecting.md").write_text(
                "---\nkeyword_sets:\n  - relay-protection\nkeywords:\n  - шкаф РЗА\n---\n# Rules\n",
                encoding="utf-8",
            )

            ks = kw_mod.load_keyword_set("relay-protection", workspace=gov)
            self.assertEqual(ks.id, "relay-protection")
            self.assertEqual(kw_mod.validate_keyword_set(ks), [])
            self.assertIn("271231.900.000012", ks.all_search_terms())

            terms, loaded_sets = kw_mod.resolve_workspace_keywords(gov, platform="goszakup")
            self.assertEqual([s.id for s in loaded_sets], ["relay-protection"])
            self.assertIn("реле защиты", terms)
            self.assertIn("қорғаныс релесі", terms)
            self.assertIn("271231.900.000012", terms)
            self.assertIn("шкаф РЗА", terms)

            with self.assertRaises(err_mod.KeywordSetNotFoundError) as ctx:
                kw_mod.load_keyword_set("nonexistent", workspace=gov)
            self.assertEqual(ctx.exception.exit_code, 11)

    def test_scan_docs_matches_boost_and_disqualifiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keywords").mkdir()
            (root / "keywords" / "relay-protection.yaml").write_text(SAMPLE_YAML, encoding="utf-8")

            lot_good = root / "goszakup" / "1_selecting" / "18104450-1_relay"
            (lot_good / "docs").mkdir(parents=True)
            (lot_good / "docs" / "spec.txt").write_text(
                "Поставка терминала РЗА с поддержкой протокола IEC 61850 и Modbus.\n",
                encoding="utf-8",
            )
            res_good = kw_mod.scan_docs(lot_good, ["relay-protection"], workspace=root / "goszakup")
            self.assertEqual(res_good["verdict"], "strong_match")
            self.assertFalse(res_good["disqualified"])
            self.assertEqual(res_good["matched_must_any"], ["РЗА"])
            self.assertEqual(res_good["matched_boost"], ["IEC 61850", "Modbus"])
            self.assertGreater(res_good["score"], 0)
            self.assertTrue(len(res_good["snippets"]) >= 3)

            lot_bad = root / "goszakup" / "1_selecting" / "18104451-1_smr"
            (lot_bad / "docs").mkdir(parents=True)
            (lot_bad / "docs" / "spec.docx").write_bytes(
                make_docx_bytes("Терминал БМРЗ и строительно-монтажные работы на подстанции.")
            )
            res_bad = kw_mod.scan_docs(lot_bad, ["relay-protection"], workspace=root / "goszakup")
            self.assertTrue(res_bad["disqualified"])
            self.assertEqual(res_bad["verdict"], "disqualified")
            self.assertEqual(res_bad["matched_must_any"], ["БМРЗ"])
            self.assertEqual(res_bad["matched_exclude"], ["строительно-монтажные работы"])

    def test_apply_keyword_filters_all_rules(self):
        now = datetime(2026, 5, 1, 12, 0, 0, tzinfo=ALMATY)
        ks = kw_mod.KeywordSet(
            id="filtered",
            name="Filtered",
            filters={
                "min_budget": 1000000,
                "max_budget": 10000000,
                "methods": ["Запрос ценовых предложений", "Открытый конкурс"],
                "regions": ["Алматы", "Астана"],
                "exclude_customers": ["Черный список"],
                "min_days_left": 3,
            },
        )
        lots = [
            {
                "id": 1,
                "budget_kzt": 5000000,
                "method": "Запрос ценовых предложений",
                "location": "г. Алматы",
                "buyer": "ГКП Водоканал",
                "deadline_almaty": "2026-05-10T18:00:00+05:00",
            },
            {
                "id": 2,
                "budget_kzt": 500000,  # too small
                "method": "Запрос ценовых предложений",
                "location": "г. Алматы",
                "buyer": "ГКП Водоканал",
                "deadline_almaty": "2026-05-10T18:00:00+05:00",
            },
            {
                "id": 3,
                "budget_kzt": 20000000,  # too large
                "method": "Из одного источника",  # wrong method
                "location": "г. Шымкент",  # wrong region
                "buyer": "ТОО Черный список Тест",  # excluded customer
                "deadline_almaty": "2026-05-02T12:00:00+05:00",  # < 3 days left
            },
        ]
        kept, filtered = kw_mod.apply_keyword_filters(lots, [ks], now=now)
        self.assertEqual([x["id"] for x in kept], [1])
        self.assertEqual(len(filtered), 2)
        self.assertEqual(filtered[0]["reasons"], ["min_budget"])
        self.assertEqual(
            set(filtered[1]["reasons"]),
            {"max_budget", "methods", "regions", "exclude_customers", "min_days_left"},
        )
        summary = kw_mod.format_filter_summary(filtered)
        self.assertIn("Filtered out 2 lot(s)", summary)
        self.assertIn("min_budget: 1", summary)

    def test_extract_key_fields_ru_and_kk(self):
        text = (
            "Техническая спецификация\n"
            "Срок поставки: в течение 30 календарных дней с даты подписания договора.\n"
            "Гарантийный срок на оборудование составляет не менее 24 месяцев.\n"
            "Поставщик обязан предоставить сертификат происхождения СТ-KZ.\n"
            "Требуется наличие квалифицированных специалистов с опытом работы.\n"
            "Наличие собственных материальных ресурсов и собственной техники.\n"
        )
        kf = kw_mod.extract_key_fields(text)
        self.assertEqual(len(kf["delivery_terms"]), 1)
        self.assertIn("30 календарных дней", kf["delivery_terms"][0])
        self.assertEqual(len(kf["warranty"]), 1)
        self.assertIn("24 месяцев", kf["warranty"][0])
        self.assertTrue(kf["st_kz_or_local_cert"])
        self.assertTrue(kf["requires_labor_resources"])
        self.assertTrue(kf["requires_material_resources"])

        kk_text = "Жеткізу мерзімі: 15 күн.\nКепілдік мерзімі: 12 ай.\n"
        kf_kk = kw_mod.extract_key_fields(kk_text)
        self.assertEqual(len(kf_kk["delivery_terms"]), 1)
        self.assertEqual(len(kf_kk["warranty"]), 1)
        self.assertFalse(kf_kk["st_kz_or_local_cert"])

    def test_scan_docs_scanned_pdf_ocr_fallback_success_and_missing_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keywords").mkdir()
            (root / "keywords" / "relay-protection.yaml").write_text(SAMPLE_YAML, encoding="utf-8")
            lot_dir = root / "goszakup" / "1_selecting" / "18104499-1_scan"
            (lot_dir / "docs").mkdir(parents=True)
            pdf_path = lot_dir / "docs" / "spec.pdf"
            pdf_path.write_bytes(b"%PDF-1.4\n%fake scanned pdf\n")

            def fake_run(cmd, *args, **kwargs):
                if cmd[0] == "pdftotext":
                    return subprocess.CompletedProcess(cmd, 0, stdout=b"   \n", stderr=b"")
                if cmd[0] == "tesseract" and "--list-langs" in cmd:
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout="List of available languages:\neng\nkaz\nrus\n", stderr=""
                    )
                if cmd[0] == "pdftoppm":
                    prefix = Path(cmd[-1])
                    (prefix.parent / f"{prefix.name}-1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if cmd[0] == "tesseract":
                    ocr_text = (
                        "Терминал РЗА с поддержкой IEC 61850.\n"
                        "Срок поставки: 20 дней.\n"
                        "Гарантия: 12 месяцев.\n"
                        "Сертификат ST-KZ обязателен.\n"
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=ocr_text.encode("utf-8"), stderr=b"")
                raise AssertionError(f"Unexpected command: {cmd}")

            with patch.object(kw_mod.shutil, "which", return_value="/usr/bin/pdftoppm"), \
                 patch.object(kw_mod.subprocess, "run", side_effect=fake_run):
                report = kw_mod.scan_docs(lot_dir, ["relay-protection"], workspace=root / "goszakup")

            self.assertEqual(report["verdict"], "strong_match")
            self.assertEqual(len(report["ocr_events"]), 1)
            self.assertTrue(report["ocr_events"][0]["ocr_used"])
            self.assertFalse(report["ocr_events"][0]["ocr_skipped"])
            self.assertEqual(report["ocr_events"][0]["ocr_langs"], "rus+kaz+eng")
            self.assertTrue(report["key_fields"]["st_kz_or_local_cert"])
            self.assertEqual(len(report["key_fields"]["delivery_terms"]), 1)
            self.assertEqual(len(report["key_fields"]["warranty"]), 1)

            # Missing pdftoppm / tesseract: gracefully records ocr_skipped without crashing
            def fake_run_no_ocr(cmd, *args, **kwargs):
                if cmd[0] == "pdftotext":
                    return subprocess.CompletedProcess(cmd, 0, stdout=b"short", stderr=b"")
                raise FileNotFoundError("tesseract not found")

            with patch.object(kw_mod.shutil, "which", return_value=None), \
                 patch.object(kw_mod.subprocess, "run", side_effect=fake_run_no_ocr):
                skipped_report = kw_mod.scan_docs(lot_dir, ["relay-protection"], workspace=root / "goszakup")

            self.assertEqual(len(skipped_report["ocr_events"]), 1)
            self.assertTrue(skipped_report["ocr_events"][0]["ocr_skipped"])
            self.assertFalse(skipped_report["ocr_events"][0]["ocr_used"])
            self.assertTrue(len(skipped_report["ocr_warnings"]) >= 1)

    def test_learn_keywords_suggests_tru_phrases_and_excludes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keywords").mkdir()
            (root / "keywords" / "relay-protection.yaml").write_text(SAMPLE_YAML, encoding="utf-8")

            # Positive lots across goszakup and samruk
            won_lot = root / "goszakup" / "3_won" / "18100001-1_won"
            (won_lot / "docs").mkdir(parents=True)
            (won_lot / "lot.json").write_text(
                json.dumps({
                    "title": "Поставка шкафа телемеханики SCADA для подстанции",
                    "tru_code": "271231.900.000099",
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (won_lot / "docs" / "spec.txt").write_text(
                "Код ЕНС ТРУ 271231.900.000012 и 265170.000.000005\n", encoding="utf-8"
            )

            sel_lot = root / "samruk" / "1_selecting" / "1200001_200001"
            sel_lot.mkdir(parents=True)
            (sel_lot / "lot.json").write_text(
                json.dumps({
                    "title": "Шкаф телемеханики SCADA",
                    "tru_code": "271231.900.000099",
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            # Negative lots with recurring giveup reasons
            for idx in (1, 2):
                g_lot = root / "goszakup" / "1_giveup" / f"1810001{idx}-1_giveup"
                g_lot.mkdir(parents=True)
                (g_lot / "giveup.md").write_text(
                    f"# 1810001{idx}-1\n\n"
                    "- Decision — moved to `1_giveup/` on 2026-04-20 (Almaty time): Требуется дилерский сертификат завода.\n",
                    encoding="utf-8",
                )

            report = kw_mod.learn_keywords(workspace=root)
            self.assertEqual(report["stats"]["positive_lots"], 2)
            self.assertEqual(report["stats"]["negative_lots"], 2)

            suggested_trus = [item["tru_code"] for item in report["suggested_tru_codes"]]
            self.assertIn("271231.900.000099", suggested_trus)
            self.assertIn("265170.000.000005", suggested_trus)
            # Already in relay-protection.yaml, must not be suggested again
            self.assertNotIn("271231.900.000012", suggested_trus)

            suggested_phrases = [item["phrase"] for item in report["suggested_phrases"]]
            self.assertTrue(any("scada" in p or "телемеханики" in p for p in suggested_phrases))

            suggested_excludes = [item["term"] for item in report["suggested_exclude_terms"]]
            self.assertTrue(any("дилерский" in t or "сертификат" in t for t in suggested_excludes))
            self.assertEqual(report["recurring_giveup_reasons"][0]["count"], 2)

    def test_multi_set_allowlist_filter_does_not_restrict_unrestricted_sets(self):
        ks_restricted = kw_mod.KeywordSet(
            id="local-only",
            name="Local Only",
            search_terms={"ru": ["сайт"]},
            filters={"regions": ["Алматы"], "methods": ["ЗЦП"]},
        )
        ks_unrestricted = kw_mod.KeywordSet(
            id="nationwide",
            name="Nationwide",
            search_terms={"ru": ["реле"]},
            filters={},
        )
        lots = [
            {"id": 1, "location": "г. Астана", "method": "Открытый конкурс", "budget_kzt": 1000000},
            {"id": 2, "location": "г. Алматы", "method": "ЗЦП", "budget_kzt": 1000000},
        ]
        # Mixed restricted + unrestricted -> allowlists must NOT filter out lot 1
        kept, dropped = kw_mod.apply_keyword_filters(lots, [ks_restricted, ks_unrestricted])
        self.assertEqual([l["id"] for l in kept], [1, 2])
        self.assertEqual(dropped, [])

        # Both sets specify regions -> union allowlist IS enforced
        ks_astana = kw_mod.KeywordSet(
            id="astana-only",
            name="Astana Only",
            search_terms={"ru": ["реле"]},
            filters={"regions": ["Шымкент"]},
        )
        kept2, dropped2 = kw_mod.apply_keyword_filters(lots, [ks_restricted, ks_astana])
        self.assertEqual([l["id"] for l in kept2], [2])
        self.assertEqual([d["lot"]["id"] for d in dropped2], [1])

    def test_ocr_page_sort_key_orders_numerically(self):
        pages = [Path("page-10.png"), Path("page-2.png"), Path("page-1.png"), Path("page-11.png")]
        ordered = [p.name for p in sorted(pages, key=kw_mod._ocr_page_sort_key)]
        self.assertEqual(ordered, ["page-1.png", "page-2.png", "page-10.png", "page-11.png"])

    def test_learn_keywords_filters_metadata_stopwords_and_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            g_lot = root / "goszakup" / "1_giveup" / "18100099-1_noise"
            g_lot.mkdir(parents=True)
            (g_lot / "giveup.md").write_text(
                "# 18100099-1\n\n"
                "- Scope — monthly maintenance through 2026-12-31 per month.\n"
                "- Findings — checked on 2026-04-19.\n"
                "- Decision — moved to `1_giveup/` on 2026-04-19 (Almaty time): Требуется лицензия МЧС.\n",
                encoding="utf-8",
            )
            report = kw_mod.learn_keywords(workspace=root)
            terms = {item["term"] for item in report["suggested_exclude_terms"]}
            for noisy in ("scope", "findings", "through", "per", "month", "2026-04-19", "2026-12-31"):
                self.assertNotIn(noisy, terms)
            self.assertTrue(any("лицензия" in t or "мчс" in t for t in terms))


if __name__ == "__main__":
    unittest.main()
