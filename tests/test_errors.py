"""Unit tests for zakup_core.errors typed error codes, exit codes, and formatting."""
import io
import json
from pathlib import Path
import sys
import unittest
from urllib.error import HTTPError, URLError

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from zakup_core import errors as err_mod  # noqa: E402


EXPECTED_CODES = {
    "CLI_USAGE_ERROR": 2,
    "PARTIAL_SEARCH_FAILURE": 2,
    "WORKSPACE_CONFIG_ERROR": 10,
    "KEYWORD_SET_NOT_FOUND": 11,
    "INVALID_STATE_TRANSITION": 12,
    "AUTH_REQUIRED": 20,
    "SESSION_EXPIRED": 21,
    "NCALAYER_UNAVAILABLE": 22,
    "NETWORK_TIMEOUT": 30,
    "RATE_LIMITED": 31,
    "NETWORK_ERROR": 32,
    "UPSTREAM_HTTP_ERROR": 40,
    "PORTAL_PARSE_ERROR": 41,
    "BROWSER_UNAVAILABLE": 42,
    "NOT_FOUND": 50,
    "LOT_CLOSED": 51,
    "DOWNLOAD_FAILED": 60,
    "EXTRACT_FAILED": 61,
}


class ErrorCodesTests(unittest.TestCase):
    def test_all_required_error_codes_and_exit_codes_registered(self):
        for code, expected_exit in EXPECTED_CODES.items():
            self.assertIn(code, err_mod.ERROR_CODES)
            exit_code, cls = err_mod.ERROR_CODES[code]
            self.assertEqual(exit_code, expected_exit)
            instance = cls("boom", platform="goszakup", hint="try again", details={"k": "v"})
            self.assertEqual(instance.code, code)
            self.assertEqual(instance.exit_code, expected_exit)
            self.assertEqual(instance.platform, "goszakup")
            self.assertEqual(instance.hint, "try again")
            self.assertEqual(instance.details, {"k": "v"})

    def test_format_error_text_and_json(self):
        err = err_mod.SessionExpiredError(
            "Session redirected to /sso",
            platform="goszakup",
            hint="Run zakup-goszakup login",
            details={"session": "egov"},
        )
        text = err_mod.format_error(err, as_json=False)
        self.assertIn("[SESSION_EXPIRED] (goszakup) Session redirected to /sso", text)
        self.assertIn("Hint: Run zakup-goszakup login", text)

        raw_json = err_mod.format_error(err, as_json=True)
        data = json.loads(raw_json)
        self.assertTrue(data["error"])
        self.assertEqual(data["code"], "SESSION_EXPIRED")
        self.assertEqual(data["exit_code"], 21)
        self.assertEqual(data["platform"], "goszakup")
        self.assertEqual(data["hint"], "Run zakup-goszakup login")
        self.assertEqual(data["details"], {"session": "egov"})

    def test_handle_cli_error_writes_to_stream_and_returns_exit_code(self):
        buf = io.StringIO()
        err = err_mod.KeywordSetNotFoundError("Missing set 'relay'", hint="Check keywords/")
        rc = err_mod.handle_cli_error(err, as_json=True, stream=buf)
        self.assertEqual(rc, 11)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["code"], "KEYWORD_SET_NOT_FOUND")
        self.assertEqual(payload["exit_code"], 11)

    def test_classify_network_error(self):
        e429 = HTTPError("https://zakup.gov.kz/api", 429, "Too Many Requests", {}, None)
        wrapped = err_mod.classify_network_error(e429, platform="goszakup")
        self.assertIsInstance(wrapped, err_mod.RateLimitedError)
        self.assertEqual(wrapped.exit_code, 31)

        e503 = HTTPError("https://zakup.gov.kz/api", 503, "Unavailable", {}, None)
        self.assertIsInstance(err_mod.classify_network_error(e503), err_mod.UpstreamHttpError)

        e404 = HTTPError("https://zakup.gov.kz/api", 404, "Not Found", {}, None)
        self.assertIsInstance(err_mod.classify_network_error(e404), err_mod.NotFoundError)

        timeout_err = err_mod.classify_network_error(URLError(TimeoutError("timed out")))
        self.assertIsInstance(timeout_err, err_mod.NetworkTimeoutError)
        self.assertEqual(timeout_err.exit_code, 30)

        net_err = err_mod.classify_network_error(URLError("dns failure"))
        self.assertIsInstance(net_err, err_mod.NetworkError)
        self.assertEqual(net_err.exit_code, 32)

    def test_zakup_argument_parser_raises_cli_usage_error_with_platform(self):
        parser = err_mod.ZakupArgumentParser(prog="zakup-test", platform="samruk")
        sub = parser.add_subparsers(dest="cmd", required=True)
        p_find = sub.add_parser("find")
        p_find.add_argument("--limit", type=int, required=True)

        with self.assertRaises(err_mod.CliUsageError) as ctx:
            parser.parse_args(["find", "--limit", "not-an-int"])
        self.assertEqual(ctx.exception.code, "CLI_USAGE_ERROR")
        self.assertEqual(ctx.exception.exit_code, 2)
        self.assertEqual(ctx.exception.platform, "samruk")


if __name__ == "__main__":
    unittest.main()
