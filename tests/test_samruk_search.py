"""Regression checks for partial results and retry scheduling."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("samruk_search", SCRIPTS / "samruk-search.py")
search = importlib.util.module_from_spec(spec)
spec.loader.exec_module(search)


class SearchTests(unittest.TestCase):
    def test_partial_rows_survive_and_retries_follow_first_pass(self):
        calls = []
        sessions = []

        @contextlib.contextmanager
        def browser():
            sessions.append("open")
            try:
                yield object()
            finally:
                sessions.append("close")

        def lookup(session, **kwargs):
            word = kwargs["keywords"][0]
            timeout = kwargs["response_timeout"]
            calls.append((word, timeout, kwargs["skip_ids"], kwargs["limit"]))
            row = {"id": 1, "number": 1, "nameRu": "relay", "advertStatus": "PUBLISHED"}
            if word == "bad":
                return {
                    "rows": [row] if timeout == 25 else [],
                    "visited": [1],
                    "error": "simulated body timeout",
                }
            return {"rows": [dict(row, id=2, number=2)], "visited": [2], "error": None}

        output = io.StringIO()
        args = [str(SCRIPTS / "samruk-search.py"), "--jobs", "1", "--stream",
                "--all-status", "--limit", "2", "bad", "good"]
        with patch.object(search, "browser_session", browser), patch.object(search, "browser_search", lookup), \
                patch.object(sys, "argv", args), contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(search.main(), 2)

        self.assertEqual([call[:2] for call in calls],
                         [("bad", 25), ("good", 25), ("bad", 40), ("bad", 60)])
        self.assertEqual(calls[2][2:], ([1], 1))
        self.assertEqual({json.loads(line)["announcement"] for line in output.getvalue().splitlines()}, {"1", "2"})
        self.assertEqual(sessions.count("open"), sessions.count("close"))


if __name__ == "__main__":
    unittest.main()
