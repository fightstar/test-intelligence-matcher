"""Live adjudicator for the Anthropic Messages API (ADR-24).

Provider-specific code lives only in this module. It is imported only when a profile selects
`matcher.adapter = "anthropic"` and the run is started with `--live`. The engine core sees only the
Adjudicator protocol, AdjudicatorResponse and AdapterError.

Standard library only (ADR-04): one non-streaming POST to `<base_url>/v1/messages` per requirement, with
the existing prompt as the user message and the existing response schema as structured output
(`output_config.format`, type `json_schema`).

Credentials: the API key is read from the environment variable named by `api_key_env`. It is sent only
in the `x-api-key` header, never stored, never part of the identity, and replaced by `[REDACTED]` in every
error message this module produces.

request_sent semantics (see AdapterError):
- False: the request was certainly not processed (configuration error, connection refused, DNS failure,
  or a definitive rejection such as 400, 401, 403, 404 or 413). Resume retries it.
- None: the outcome is unknown (timeout, connection reset, 5xx, unreadable response). It is never resent
  without `--retry-interrupted`.
429 and 529 are rejections before processing. They are retried here a bounded number of times, then
reported as request_sent=False.
"""

from __future__ import annotations

import copy
import http.client
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from typing import Callable

from .adjudicators import AdapterError, AdjudicatorResponse
from .common import digest
from .prompt import RESPONSE_SCHEMA, render_prompt

ADAPTER_NAME = "anthropic"
REQUEST_FORMAT = "anthropic-messages/structured-json/1"
DEFAULT_API_VERSION = "2026-10-21"
DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_API_KEY_ENV = "ANTHROPIC_API_KEY"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
REDACTED = "[REDACTED]"

_SETTING_KEYS = {"model", "api_key_env", "base_url", "api_version", "max_tokens", "effort",
                 "timeout_seconds", "rate_limit_retries", "max_retry_wait_seconds"}
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")

# JSON Schema keywords that structured outputs does not support. They are removed from the schema sent to
# the provider only; the full schema is still enforced by validation.validate_response.
_UNSUPPORTED_SCHEMA_KEYS = {"pattern", "minLength", "maxLength", "minItems", "maxItems", "uniqueItems",
                            "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"}
_DEFINITIVE_REJECTIONS = {400, 401, 402, 403, 404, 405, 409, 413, 415, 422}
_RETRYABLE = {429, 529}
_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_ERROR_BODY_LIMIT = 500


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: it would forward the x-api-key header to another location."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib signature
        return None


def _default_opener() -> Callable:
    return urllib.request.build_opener(_NoRedirect()).open


def provider_schema(schema: dict | None = None) -> dict:
    """The response schema in the form structured outputs accepts.

    Unsupported constraint keywords are dropped, and a type list such as ["string", "null"] becomes an
    equivalent anyOf. The transformation is deterministic; the original schema stays the contract.
    """
    def convert(node):
        if isinstance(node, list):
            return [convert(n) for n in node]
        if not isinstance(node, dict):
            return node
        out = {k: convert(v) for k, v in node.items() if k not in _UNSUPPORTED_SCHEMA_KEYS}
        if isinstance(out.get("type"), list):
            types = out.pop("type")
            out["anyOf"] = [{"type": t} for t in types]
        return out

    return convert(copy.deepcopy(RESPONSE_SCHEMA if schema is None else schema))


class _Settings:
    def __init__(self, table: object):
        if not isinstance(table, dict):
            raise AdapterError("[anthropic] table is required for the anthropic adapter", request_sent=False)
        unknown = sorted(set(table) - _SETTING_KEYS)
        if unknown:
            raise AdapterError(f"[anthropic] unknown setting(s): {', '.join(unknown)}", request_sent=False)

        model = table.get("model")
        if not isinstance(model, str) or not model.strip():
            raise AdapterError("anthropic.model is required (no default model is built in)", request_sent=False)
        self.model = model.strip()

        env = table.get("api_key_env", DEFAULT_API_KEY_ENV)
        if not isinstance(env, str) or not _ENV_NAME_RE.match(env):
            raise AdapterError("anthropic.api_key_env must be an environment variable name", request_sent=False)
        self.api_key_env = env

        base_url = table.get("base_url", DEFAULT_BASE_URL)
        if not isinstance(base_url, str) or not _is_allowed_url(base_url):
            raise AdapterError("anthropic.base_url must be an https:// URL (http:// only for localhost)",
                               request_sent=False)
        self.base_url = base_url.rstrip("/")

        version = table.get("api_version", DEFAULT_API_VERSION)
        if not isinstance(version, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", version):
            raise AdapterError("anthropic.api_version must be a date such as 2026-10-21", request_sent=False)
        self.api_version = version

        self.max_tokens = _int(table, "max_tokens", 16000, 1, 1_000_000)
        self.timeout_seconds = _int(table, "timeout_seconds", 600, 1, 3600)
        self.rate_limit_retries = _int(table, "rate_limit_retries", 2, 0, 10)
        self.max_retry_wait_seconds = _int(table, "max_retry_wait_seconds", 60, 0, 600)

        effort = table.get("effort")
        if effort is not None and effort not in EFFORTS:
            raise AdapterError(f"anthropic.effort must be one of {list(EFFORTS)}", request_sent=False)
        self.effort = effort


def _int(table: dict, key: str, default: int, low: int, high: int) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise AdapterError(f"anthropic.{key} must be an integer between {low} and {high}", request_sent=False)
    return value


def _is_allowed_url(url: str) -> bool:
    if url.startswith("https://") and len(url) > len("https://"):
        return True
    return any(url == f"http://{h}" or url.startswith((f"http://{h}:", f"http://{h}/")) for h in _LOCAL_HOSTS)


class AnthropicAdjudicator:
    """One structured-output Messages API call per requirement."""

    name = ADAPTER_NAME

    def __init__(self, table: object, *, environ: dict | None = None,
                 opener: Callable | None = None, sleep: Callable[[float], None] | None = None,
                 clock: Callable[[], float] | None = None):
        self.settings = _Settings(table)
        env = os.environ if environ is None else environ
        key = env.get(self.settings.api_key_env, "")
        if not key or not key.strip():
            raise AdapterError(
                f"environment variable {self.settings.api_key_env} is not set; the API key is read only from "
                "the environment", request_sent=False)
        self._api_key = key.strip()
        self._opener = opener or _default_opener()
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._schema = provider_schema()

    def __repr__(self) -> str:  # never show the key
        return f"AnthropicAdjudicator(model={self.settings.model!r})"

    def identity(self) -> dict:
        """Everything that changes what is asked of the model. Never the key or its variable name."""
        s = self.settings
        return {
            "adapter": self.name,
            "requestFormat": REQUEST_FORMAT,
            "model": s.model,
            "baseUrl": s.base_url,
            "apiVersion": s.api_version,
            "maxTokens": s.max_tokens,
            "effort": s.effort,
            "providerSchemaSha256": digest(self._schema),
        }

    def redact(self, text: str) -> str:
        return text.replace(self._api_key, REDACTED) if self._api_key else text

    def request_body(self, request: dict) -> dict:
        output_config: dict = {"format": {"type": "json_schema", "schema": self._schema}}
        if self.settings.effort:
            output_config["effort"] = self.settings.effort
        return {
            "model": self.settings.model,
            "max_tokens": self.settings.max_tokens,
            "messages": [{"role": "user", "content": render_prompt(request)}],
            "output_config": output_config,
        }

    def adjudicate(self, request: dict) -> AdjudicatorResponse:
        try:
            return self._adjudicate(request)
        except AdapterError as exc:
            raise AdapterError(self.redact(str(exc)), request_sent=exc.request_sent) from None
        except Exception as exc:  # noqa: BLE001 - unknown failure: the request may have been processed
            raise AdapterError(self.redact(f"unexpected adapter failure: {type(exc).__name__}: {exc}"),
                               request_sent=None) from None

    def _adjudicate(self, request: dict) -> AdjudicatorResponse:
        body = json.dumps(self.request_body(request), ensure_ascii=False).encode("utf-8")
        url = f"{self.settings.base_url}/v1/messages"
        headers = {"content-type": "application/json", "anthropic-version": self.settings.api_version,
                   "x-api-key": self._api_key}
        retries = 0
        started = self._clock()
        while True:
            http_request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with self._opener(http_request, timeout=self.settings.timeout_seconds) as response:
                    status = response.status
                    request_id = response.headers.get("request-id")
                    try:
                        payload = response.read()
                    except (TimeoutError, socket.timeout, http.client.IncompleteRead, ConnectionError) as exc:
                        raise AdapterError(f"response could not be read completely ({type(exc).__name__}); "
                                           "the request was processed", request_sent=None) from None
                duration_ms = int((self._clock() - started) * 1000)
                return self._response(status, request_id, payload, duration_ms, retries)
            except urllib.error.HTTPError as exc:
                status = exc.code
                info = _error_info(exc)
                if status in _RETRYABLE and info["errorCode"] != "enforced_spend_limit_reached" \
                        and retries < self.settings.rate_limit_retries:
                    retries += 1
                    self._sleep(self._wait_seconds(exc, retries))
                    continue
                raise AdapterError(self._http_message(status, info, retries),
                                   request_sent=_sent_for_status(status)) from None
            except urllib.error.URLError as exc:
                raise AdapterError(f"network failure: {_reason(exc.reason)}",
                                   request_sent=_sent_for_reason(exc.reason)) from None
            except (TimeoutError, socket.timeout):
                raise AdapterError(f"request timed out after {self.settings.timeout_seconds} s; the outcome "
                                   "is unknown", request_sent=None) from None
            except (ConnectionError, http.client.HTTPException, OSError) as exc:
                raise AdapterError(f"connection failure: {type(exc).__name__}; the outcome is unknown",
                                   request_sent=None) from None

    def _wait_seconds(self, exc: urllib.error.HTTPError, retry: int) -> float:
        cap = self.settings.max_retry_wait_seconds
        header = exc.headers.get("retry-after") if exc.headers else None
        try:
            wait = float(header) if header is not None else float(2 ** retry)
        except ValueError:
            wait = float(2 ** retry)
        return max(0.0, min(wait, float(cap)))

    def _http_message(self, status: int, info: dict, retries: int) -> str:
        kind = {401: "authentication failed", 403: "permission denied", 402: "billing error",
                404: "model or endpoint not found", 429: "rate limited", 529: "provider overloaded",
                400: "request rejected", 413: "request too large"}.get(
            status, "provider error" if status >= 500 else "request rejected")
        if info["errorCode"] == "enforced_spend_limit_reached":
            kind = "spend limit reached"
        parts = [f"HTTP {status} {kind}"]
        if info["type"]:
            parts.append(f"type {info['type']}")
        if info["errorCode"]:
            parts.append(f"code {info['errorCode']}")
        if info["requestId"]:
            parts.append(f"request-id {info['requestId']}")
        if retries:
            parts.append(f"after {retries} retr{'y' if retries == 1 else 'ies'}")
        if info["message"]:
            parts.append(f"message: {info['message']}")
        if _sent_for_status(status) is None:
            parts.append("the outcome is unknown and the request is not resent automatically")
        return "; ".join(parts)

    def _response(self, status: int, request_id: str | None, payload: bytes, duration_ms: int,
                  retries: int) -> AdjudicatorResponse:
        metadata = {"provider": self.name, "requestId": request_id, "httpStatus": status,
                    "durationMs": duration_ms, "rateLimitRetries": retries}
        text = payload.decode("utf-8", errors="replace")
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            message = None
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            # Processed (and possibly billed), but not a Messages API body. Recorded, never resent.
            metadata["stopReason"] = None
            return AdjudicatorResponse(self.redact(text), self.name, self.settings.model,
                                       completion="malformed", metadata=metadata)
        stop_reason = message.get("stop_reason")
        usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
        metadata.update({
            "messageId": message.get("id") if isinstance(message.get("id"), str) else None,
            "stopReason": stop_reason if isinstance(stop_reason, str) else None,
            "usage": {k: usage[k] for k in _USAGE_KEYS
                      if isinstance(usage.get(k), int) and not isinstance(usage.get(k), bool)},
        })
        if stop_reason == "refusal" and isinstance(message.get("stop_details"), dict):
            details = message["stop_details"]
            metadata["refusalCategory"] = details.get("category") if isinstance(details.get("category"), str) \
                else None
        raw_text = "".join(block.get("text", "") for block in message["content"]
                           if isinstance(block, dict) and block.get("type") == "text"
                           and isinstance(block.get("text"), str))
        completion = {"end_turn": "complete", "max_tokens": "truncated", "refusal": "refused"}.get(
            stop_reason, "incomplete")
        model = message.get("model") if isinstance(message.get("model"), str) else self.settings.model
        return AdjudicatorResponse(self.redact(raw_text), self.name, model, completion=completion,
                                   metadata=metadata)


def _error_info(exc: urllib.error.HTTPError) -> dict:
    info = {"type": None, "errorCode": None, "message": None,
            "requestId": exc.headers.get("request-id") if exc.headers else None}
    try:
        raw = exc.read()
    except Exception:  # noqa: BLE001 - the body is optional diagnostics
        raw = b""
    try:
        body = json.loads(raw.decode("utf-8", errors="replace")) if raw else None
    except json.JSONDecodeError:
        body = None
    if isinstance(body, dict):
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        info["type"] = error.get("type") if isinstance(error.get("type"), str) else None
        details = error.get("details") if isinstance(error.get("details"), dict) else {}
        info["errorCode"] = details.get("error_code") if isinstance(details.get("error_code"), str) else None
        message = error.get("message")
        info["message"] = message[:_ERROR_BODY_LIMIT] if isinstance(message, str) else None
        if not info["requestId"] and isinstance(body.get("request_id"), str):
            info["requestId"] = body["request_id"]
    elif raw:
        info["message"] = raw.decode("utf-8", errors="replace")[:_ERROR_BODY_LIMIT]
    return info


def _sent_for_status(status: int) -> bool | None:
    """False: rejected without processing. None: may have been processed."""
    if status in _RETRYABLE or status in _DEFINITIVE_REJECTIONS or status < 500:
        return False
    return None


def _sent_for_reason(reason: object) -> bool | None:
    """A failure before the connection carried the request is certainly unsent."""
    if isinstance(reason, (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError)):
        return False
    return None


def _reason(reason: object) -> str:
    if isinstance(reason, BaseException):
        return f"{type(reason).__name__}"
    return str(reason)[:200]


def create(settings) -> AnthropicAdjudicator:
    return AnthropicAdjudicator(settings.adapter_settings)
