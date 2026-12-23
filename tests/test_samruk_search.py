"""Regression checks for partial results and retry scheduling in Samruk search."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from platforms.samruk import cli as samruk_cli  # noqa: E402
from platforms.samruk import search  # noqa: E402
from zakup_core.errors import BrowserUnavailableError  # noqa: E402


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
        argv = ["--jobs", "1", "--stream", "--all-status", "--limit", "2", "bad", "good"]
        with patch.object(search, "browser_session", browser), \
             patch.object(search, "browser_search", lookup), \
             contextlib.redirect_stdout(output), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(search.main(argv), 2)

        self.assertEqual([call[:2] for call in calls],
                         [("bad", 25), ("good", 25), ("bad", 40), ("bad", 60)])
        self.assertEqual(calls[2][2:], ([1], 1))
        self.assertEqual({json.loads(line)["announcement"] for line in output.getvalue().splitlines()}, {"1", "2"})
        self.assertEqual(sessions.count("open"), sessions.count("close"))

    def test_samruk_cli_emits_structured_json_zakup_errors(self):
        @contextlib.contextmanager
        def browser():
            yield object()

        def partial_lookup(session, **kwargs):
            word = kwargs["keywords"][0]
            if word == "bad":
                return {"rows": [], "visited": [], "error": "simulated timeout"}
            return {"rows": [{"id": 2, "number": 2, "nameRu": "relay", "advertStatus": "PUBLISHED"}], "visited": [2], "error": None}

        err_buf = io.StringIO()
        with patch.object(search, "browser_session", browser), \
             patch.object(search, "browser_search", partial_lookup), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(err_buf):
            rc = samruk_cli.main(["find", "--json", "--jobs", "1", "--all-status", "bad", "good"])
        self.assertEqual(rc, 2)
        last_line = err_buf.getvalue().strip().splitlines()[-1]
        payload = json.loads(last_line)
        self.assertEqual(payload["code"], "PARTIAL_SEARCH_FAILURE")
        self.assertEqual(payload["platform"], "samruk")

        # BrowserUnavailableError propagates with exit code 42 and structured JSON
        @contextlib.contextmanager
        def missing_browser():
            raise BrowserUnavailableError("playwright-cli missing", platform="samruk")
            yield  # pragma: no cover

        err_buf2 = io.StringIO()
        with patch.object(search, "browser_session", missing_browser), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(err_buf2):
            rc2 = samruk_cli.main(["find", "--json", "--jobs", "1", "relay"])
        self.assertEqual(rc2, 42)
        last_line2 = err_buf2.getvalue().strip().splitlines()[-1]
        payload2 = json.loads(last_line2)
        self.assertEqual(payload2["code"], "BROWSER_UNAVAILABLE")
        self.assertEqual(payload2["exit_code"], 42)
        self.assertEqual(payload2["platform"], "samruk")


if __name__ == "__main__":
    unittest.main()
