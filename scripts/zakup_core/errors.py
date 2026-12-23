"""Structured typed error hierarchy and CLI error formatting for zakup-kz."""

import argparse
from http.client import HTTPException
import json
import socket
import sys
from urllib.error import HTTPError, URLError


class ZakupError(Exception):
    """Base structured error with machine-readable code and distinct exit code."""

    code = "ZAKUP_ERROR"
    exit_code = 1

    def __init__(
        self,
        message,
        *,
        code=None,
        exit_code=None,
        platform=None,
        hint=None,
        details=None,
    ):
        super().__init__(message)
        self.message = str(message)
        if code is not None:
            self.code = code
        if exit_code is not None:
            self.exit_code = int(exit_code)
        self.platform = platform
        self.hint = hint
        self.details = dict(details) if details else None

    def to_dict(self):
        payload = {
            "error": True,
            "code": self.code,
            "exit_code": self.exit_code,
            "message": self.message,
        }
        if self.platform is not None:
            payload["platform"] = self.platform
        if self.hint is not None:
            payload["hint"] = self.hint
        if self.details:
            payload["details"] = self.details
        return payload


class CliUsageError(ZakupError):
    code = "CLI_USAGE_ERROR"
    exit_code = 2


CLIUsageError = CliUsageError


class ZakupArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises typed CliUsageError instead of exiting directly."""

    def __init__(self, *args, platform=None, **kwargs):
        self.platform = platform
        super().__init__(*args, **kwargs)

    def add_subparsers(self, **kwargs):
        if "parser_class" not in kwargs and self.platform is not None:
            platform = self.platform

            class _BoundSubParser(ZakupArgumentParser):
                def __init__(self, *a, **kw):
                    kw.setdefault("platform", platform)
                    super().__init__(*a, **kw)

            kwargs["parser_class"] = _BoundSubParser
        return super().add_subparsers(**kwargs)

    def error(self, message):
        raise CliUsageError(message, platform=self.platform)


class PartialSearchFailureError(ZakupError):
    code = "PARTIAL_SEARCH_FAILURE"
    exit_code = 2


class WorkspaceConfigError(ZakupError):
    code = "WORKSPACE_CONFIG_ERROR"
    exit_code = 10


class KeywordSetNotFoundError(ZakupError):
    code = "KEYWORD_SET_NOT_FOUND"
    exit_code = 11


class InvalidStateTransitionError(ZakupError):
    code = "INVALID_STATE_TRANSITION"
    exit_code = 12


class AuthRequiredError(ZakupError):
    code = "AUTH_REQUIRED"
    exit_code = 20


class SessionExpiredError(ZakupError):
    code = "SESSION_EXPIRED"
    exit_code = 21


class NcalayerUnavailableError(ZakupError):
    code = "NCALAYER_UNAVAILABLE"
    exit_code = 22


class NetworkTimeoutError(ZakupError):
    code = "NETWORK_TIMEOUT"
    exit_code = 30


class RateLimitedError(ZakupError):
    code = "RATE_LIMITED"
    exit_code = 31


class NetworkError(ZakupError):
    code = "NETWORK_ERROR"
    exit_code = 32


class UpstreamHttpError(ZakupError):
    code = "UPSTREAM_HTTP_ERROR"
    exit_code = 40


class PortalParseError(ZakupError):
    code = "PORTAL_PARSE_ERROR"
    exit_code = 41


class BrowserUnavailableError(ZakupError):
    code = "BROWSER_UNAVAILABLE"
    exit_code = 42


class NotFoundError(ZakupError):
    code = "NOT_FOUND"
    exit_code = 50


class LotClosedError(ZakupError):
    code = "LOT_CLOSED"
    exit_code = 51


class DownloadFailedError(ZakupError):
    code = "DOWNLOAD_FAILED"
    exit_code = 60


class ExtractFailedError(ZakupError):
    code = "EXTRACT_FAILED"
    exit_code = 61


ERROR_CLASSES = (
    CliUsageError,
    PartialSearchFailureError,
    WorkspaceConfigError,
    KeywordSetNotFoundError,
    InvalidStateTransitionError,
    AuthRequiredError,
    SessionExpiredError,
    NcalayerUnavailableError,
    NetworkTimeoutError,
    RateLimitedError,
    NetworkError,
    UpstreamHttpError,
    PortalParseError,
    BrowserUnavailableError,
    NotFoundError,
    LotClosedError,
    DownloadFailedError,
    ExtractFailedError,
)

ERROR_CODES = {cls.code: (cls.exit_code, cls) for cls in ERROR_CLASSES}


def classify_network_error(exc, *, platform=None, hint=None, details=None):
    """Wrap stdlib HTTP/network exceptions into a typed ZakupError."""
    if isinstance(exc, ZakupError):
        return exc
    if isinstance(exc, HTTPError):
        merged = {"status": exc.code, **(details or {})}
        if exc.code == 429:
            return RateLimitedError(
                f"Rate limited by upstream portal (HTTP 429): {exc}",
                platform=platform,
                hint=hint or "Wait briefly and retry with fewer concurrent requests.",
                details=merged,
            )
        if exc.code in (401, 403):
            return AuthRequiredError(
                f"Authentication required (HTTP {exc.code}): {exc}",
                platform=platform,
                hint=hint or "Sign in to the portal session and retry.",
                details=merged,
            )
        if exc.code == 404:
            return NotFoundError(
                f"Resource not found on upstream portal (HTTP 404): {exc}",
                platform=platform,
                hint=hint,
                details=merged,
            )
        return UpstreamHttpError(
            f"Upstream portal returned HTTP {exc.code}: {exc}",
            platform=platform,
            hint=hint or "Retry later or open the lot directly in the portal.",
            details=merged,
        )
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return NetworkTimeoutError(
            f"Network request timed out: {exc}",
            platform=platform,
            hint=hint or "Retry later; the portal API may be slow.",
            details=details,
        )
    if isinstance(exc, URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return NetworkTimeoutError(
                f"Network request timed out: {exc}",
                platform=platform,
                hint=hint or "Retry later; the portal API may be slow.",
                details=details,
            )
        return NetworkError(
            f"Network error contacting upstream portal: {exc}",
            platform=platform,
            hint=hint or "Check connectivity and retry.",
            details=details,
        )
    if isinstance(exc, (HTTPException, OSError)):
        return NetworkError(
            f"Transport error contacting upstream portal: {exc}",
            platform=platform,
            hint=hint or "Retry later.",
            details=details,
        )
    return ZakupError(str(exc), platform=platform, hint=hint, details=details)


def format_error(err, as_json=False):
    """Format a ZakupError (or generic Exception) for CLI stderr output."""
    if not isinstance(err, ZakupError):
        err = ZakupError(str(err) or err.__class__.__name__)
    if as_json:
        return json.dumps(err.to_dict(), ensure_ascii=False)
    prefix = f"[{err.code}]"
    if err.platform:
        prefix = f"{prefix} ({err.platform})"
    lines = [f"{prefix} {err.message}"]
    if err.hint:
        lines.append(f"Hint: {err.hint}")
    return "\n".join(lines)


def handle_cli_error(err, as_json=False, stream=None):
    """Print formatted error to stderr (or stream) and return its exit code."""
    target = stream if stream is not None else sys.stderr
    if not isinstance(err, ZakupError):
        err = ZakupError(str(err) or err.__class__.__name__)
    print(format_error(err, as_json=as_json), file=target)
    return err.exit_code
