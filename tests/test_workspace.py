"""Unit tests for zakup_core.workspace numbered layout, folder-only enforcement, and transitions."""
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from zakup_core import errors as err_mod  # noqa: E402
from zakup_core import workspace as ws_mod  # noqa: E402


class WorkspaceTests(unittest.TestCase):
    def test_normalize_state_and_legacy_aliases(self):
        self.assertEqual(ws_mod.normalize_state("1_selecting"), "1_selecting")
        self.assertEqual(ws_mod.normalize_state("selecting"), "1_selecting")
        self.assertEqual(ws_mod.normalize_state("review"), "1_selecting")
        self.assertEqual(ws_mod.normalize_state("giveup"), "1_giveup")
        self.assertEqual(ws_mod.normalize_state("submitted"), "2_submitted")
        self.assertEqual(ws_mod.normalize_state("won"), "3_won")
        self.assertEqual(ws_mod.normalize_state("lost"), "3_lost")
        self.assertEqual(ws_mod.normalize_state("unwin"), "3_lost")
        with self.assertRaises(err_mod.CliUsageError):
            ws_mod.normalize_state("bogus")

    def test_detect_platform_and_selecting_rules_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gov = root / "goszakup"
            sk = root / "samruk-kazyna"
            et = root / "eurasiantech"
            for d in (gov, sk, et):
                (d / "1_selecting").mkdir(parents=True)
            (gov / "1_selecting" / "selecting.md").write_text("---\nkeyword_sets: [web]\n---\n", encoding="utf-8")
            (sk / "selecting.md").write_text("---\nkeywords: [relay]\n---\n", encoding="utf-8")

            self.assertEqual(ws_mod.detect_platform(gov), "goszakup")
            self.assertEqual(ws_mod.detect_platform(sk), "samruk")
            self.assertEqual(ws_mod.detect_platform(et), "eurasiantech")
            self.assertEqual(ws_mod.find_selecting_rules(gov), gov / "1_selecting" / "selecting.md")
            self.assertEqual(ws_mod.find_selecting_rules(sk), sk / "selecting.md")

    def test_save_candidates_and_folder_only_transitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            lots = [{"announcement": "18104450-1", "lot": "89635242-ЗЦП1", "title": "Test"}]
            saved = ws_mod.save_candidates(ws, lots, summary=False, print_paths=False)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0], Path("1_selecting/18104450-1_89635242-ЗЦП1"))
            self.assertTrue((ws / "1_selecting" / "18104450-1_89635242-ЗЦП1" / "docs").is_dir())
            self.assertTrue((ws / "1_selecting" / "18104450-1_89635242-ЗЦП1" / "lot.json").is_file())

            # Move 1_selecting -> 1_giveup (using legacy alias 'giveup')
            now = datetime(2026, 4, 20, 12, 0, 0, tzinfo=ws_mod.ALMATY)
            dest = ws_mod.move_record(
                ws, "18104450-1", "89635242-ЗЦП1", "giveup",
                evidence="Requires license", now=now,
            )
            self.assertEqual(dest, Path("1_giveup/18104450-1_89635242-ЗЦП1"))
            # Folder-only enforcement: giveup.md lives INSIDE the folder, no loose .md in 1_giveup/
            loose_md = list((ws / "1_giveup").glob("*.md"))
            self.assertEqual(loose_md, [])
            self.assertTrue((ws / dest / "giveup.md").is_file())
            self.assertIn("Requires license", (ws / dest / "giveup.md").read_text(encoding="utf-8"))

            # Move 1_giveup -> 1_selecting (re-open allowed)
            dest2 = ws_mod.move_record(
                ws, "18104450-1", "89635242-ЗЦП1", "1_selecting",
                evidence="License not actually required",
                no_specialists=True,
                no_material_resources=True,
                now=now,
            )
            self.assertEqual(dest2, Path("1_selecting/18104450-1_89635242-ЗЦП1"))

            # Invalid transition: 1_selecting -> 3_won
            with self.assertRaises(err_mod.InvalidStateTransitionError) as ctx:
                ws_mod.move_record(ws, "18104450-1", "89635242-ЗЦП1", "won", evidence="skip")
            self.assertEqual(ctx.exception.exit_code, 12)

            # Valid: 1_selecting -> 2_submitted -> 3_lost (via 'unwin')
            dest3 = ws_mod.move_record(ws, "18104450-1", "89635242-ЗЦП1", "submitted", evidence="bid #1")
            self.assertEqual(dest3, Path("2_submitted/18104450-1_89635242-ЗЦП1"))
            dest4 = ws_mod.move_record(ws, "18104450-1", "89635242-ЗЦП1", "unwin", evidence="protocol #2")
            self.assertEqual(dest4, Path("3_lost/18104450-1_89635242-ЗЦП1"))

            history = [
                json.loads(line)
                for line in (ws / dest4 / "history.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual([h["to"] for h in history], ["1_giveup", "1_selecting", "2_submitted", "3_lost"])
            self.assertEqual(ws_mod.list_records(ws, "lost"), [dest4])


if __name__ == "__main__":
    unittest.main()
