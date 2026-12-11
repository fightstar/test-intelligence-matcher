"""Offline tests of the live Anthropic adapter (ADR-24) with a mocked HTTP transport.

No test contacts a network. Provider responses are fabricated. Passing these tests shows that the adapter
and the engine handle provider behavior safely; it says nothing about real-world semantic accuracy.
"""

from __future__ import annotations

import io
import json
import socket
import subprocess
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from test_intelligence_matcher import run as run_module
from test_intelligence_matcher.adjudicators import AdapterError, GoldenReplayAdjudicator, create_adjudicator
from test_intelligence_matcher.anthropic_adapter import (REDACTED, AnthropicAdjudicator, _UNSUPPORTED_SCHEMA_KEYS,
                                                         provider_schema)
from test_intelligence_matcher.config import ProfileError, load_profile
from test_intelligence_matcher.inventory import load_requirements
from test_intelligence_matcher.inventory import load_tests as load_test_inventory
from test_intelligence_matcher.prompt import RESPONSE_SCHEMA, build_request, render_prompt
from test_intelligence_matcher.retrieval import Retriever
from test_intelligence_matcher.run import EXIT_ATTENTION, EXIT_FAILURE, execute_run

from .support import FIXTURE, ROOT, SimulatedCrash, Workspace, read_json

KEY = "sk-test-0000-NOT-A-REAL-KEY-7f3a9c"
ENV = {"TIM_TEST_API_KEY": KEY}
TABLE = {"model": "configured-model-id", "api_key_env": "TIM_TEST_API_KEY"}
EXPECTED = read_json(FIXTURE / "expected-verdicts.json")

LIVE_PROFILE = """\
[project]
name = "Live adapter test workspace"

[tests]
non_product_projects = ["setup"]

[matcher]
requirements_inventory = "requirements-inventory.json"
test_inventory = "test-inventory.json"
output_dir = "runs"
adapter = "anthropic"
max_calls_per_invocation = 50

[anthropic]
model = "configured-model-id"
api_key_env = "TIM_TEST_API_KEY"
"""


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None, read_error=None):
        self.status = status
        self.headers = headers or {}
        self._body = body
        self._read_error = read_error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        if self._read_error:
            raise self._read_error
        return self._body


def message(text: str, *, stop_reason: str = "end_turn", model: str = "provider-model-snapshot",
            usage: dict | None = None, extra: dict | None = None) -> FakeResponse:
    body = {"id": "msg_test", "type": "message", "role": "assistant", "model": model,
            "content": [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "usage": usage or {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0}}
    body.update(extra or {})
    return FakeResponse(json.dumps(body).encode(), headers={"request-id": "req_test_1"})


def http_error(status: int, error_type: str = "api_error", *, code: str | None = None, message_text: str = "x",
               headers: dict | None = None) -> urllib.error.HTTPError:
    error = {"type": error_type, "message": message_text}
    if code:
        error["details"] = {"error_code": code}
    body = json.dumps({"type": "error", "error": error, "request_id": "req_err_1"}).encode()
    return urllib.error.HTTPError("https://api.invalid/v1/messages", status, "error", headers or {},
                                  io.BytesIO(body))


class Transport:
    """Mocked urllib opener. Each step is a FakeResponse, an exception, or a callable(request_dict)."""

    def __init__(self, *steps, default=None):
        self.steps = list(steps)
        self.default = default
        self.sent: list = []
        self.current: dict | None = None

    def __call__(self, http_request, timeout):
        self.sent.append(http_request)
        step = self.steps.pop(0) if self.steps else self.default
        if step is None:
            raise AssertionError("unexpected request")
        if isinstance(step, BaseException):
            raise step
        return step(self.current) if callable(step) else step


def golden_text(path: Path):
    golden = GoldenReplayAdjudicator(path)
    return lambda request: message(golden.adjudicate(request).raw_text)


class Harness:
    """Runs the real adapter; tells the mocked transport which request is being sent."""

    def __init__(self, adapter: AnthropicAdjudicator, transport: Transport):
        self.adapter = adapter
        self.transport = transport
        self.name = adapter.name

    def identity(self):
        return self.adapter.identity()

    def adjudicate(self, request):
        self.transport.current = request
        return self.adapter.adjudicate(request)


def adapter(transport=None, table=None, sleeps=None, **kwargs) -> AnthropicAdjudicator:
    return AnthropicAdjudicator(dict(TABLE if table is None else table), environ=ENV,
                                opener=transport or Transport(),
                                sleep=(sleeps.append if sleeps is not None else (lambda s: None)), **kwargs)


def sample_request(index: int = 0) -> dict:
    m = load_profile(FIXTURE / "profile.toml").matcher
    retriever = Retriever(load_test_inventory(m.test_inventory).items, k1=m.k1, b=m.b, top_k=m.top_k)
    requirement = load_requirements(m.requirements_inventory).items[index]
    return build_request(requirement, retriever.candidates(requirement))


def files_text(directory: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(directory.rglob("*")) if p.is_file())


class ConfigurationTests(unittest.TestCase):
    def test_model_is_required_and_has_no_default(self):
        for table in ({}, {"model": ""}, {"model": "  "}, {"api_key_env": "TIM_TEST_API_KEY"}):
            with self.subTest(table=table), self.assertRaises(AdapterError) as ctx:
                adapter(table=table)
            self.assertIn("anthropic.model is required", str(ctx.exception))
            self.assertIs(ctx.exception.request_sent, False)

    def test_invalid_settings_are_rejected_before_sending(self):
        cases = [{"base_url": "http://api.example.invalid"}, {"base_url": "ftp://x"}, {"max_tokens": 0},
                 {"max_tokens": "16000"}, {"timeout_seconds": 0}, {"rate_limit_retries": 11},
                 {"effort": "extreme"}, {"api_version": "latest"}, {"api_key_env": "BAD-NAME"},
                 {"api_key": KEY}, {"temperature": 0}]
        for extra in cases:
            transport = Transport()
            with self.subTest(extra=extra), self.assertRaises(AdapterError) as ctx:
                adapter(transport, table={**TABLE, **extra})
            self.assertIs(ctx.exception.request_sent, False)
            self.assertEqual(transport.sent, [])
            self.assertNotIn(KEY, str(ctx.exception))

    def test_missing_credentials_fail_without_sending(self):
        with self.assertRaises(AdapterError) as ctx:
            AnthropicAdjudicator(dict(TABLE), environ={}, opener=Transport())
        self.assertIn("TIM_TEST_API_KEY is not set", str(ctx.exception))
        self.assertIs(ctx.exception.request_sent, False)

    def test_identity_never_contains_credentials(self):
        a = adapter()
        text = json.dumps(a.identity()) + repr(a)
        self.assertNotIn(KEY, text)
        self.assertNotIn("TIM_TEST_API_KEY", text)
        self.assertEqual(a.identity()["model"], "configured-model-id")

    def test_live_profile_requires_its_table_and_a_call_limit(self):
        ws = Workspace(self)
        path = ws.dir / "profile.toml"
        path.write_text(LIVE_PROFILE.replace("max_calls_per_invocation = 50\n", ""), encoding="utf-8")
        with self.assertRaisesRegex(ProfileError, "max_calls_per_invocation is required"):
            load_profile(path)
        path.write_text(LIVE_PROFILE.split("[anthropic]")[0], encoding="utf-8")
        with self.assertRaisesRegex(ProfileError, r"\[anthropic\] table is required"):
            load_profile(path)
        path.write_text(LIVE_PROFILE, encoding="utf-8")
        settings = load_profile(path).matcher
        self.assertTrue(settings.live)
        self.assertEqual(settings.adapter_settings["model"], "configured-model-id")

    def test_create_adjudicator_reads_the_key_from_the_environment_only(self):
        ws = Workspace(self)
        (ws.dir / "profile.toml").write_text(LIVE_PROFILE, encoding="utf-8")
        with mock.patch.dict("os.environ", {}, clear=True), self.assertRaises(AdapterError):
            create_adjudicator(ws.profile.matcher)
        with mock.patch.dict("os.environ", ENV, clear=True):
            created = create_adjudicator(ws.profile.matcher)
        self.assertIsInstance(created, AnthropicAdjudicator)


class RequestContractTests(unittest.TestCase):
    def test_request_uses_the_existing_prompt_and_structured_output(self):
        transport = Transport(message("{}"))
        a = adapter(transport, table={**TABLE, "max_tokens": 4096, "effort": "high"})
        request = sample_request()
        a.adjudicate(request)
        sent = transport.sent[0]
        body = json.loads(sent.data)
        self.assertEqual(sent.full_url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(sent.get_method(), "POST")
        self.assertEqual(sent.get_header("X-api-key"), KEY)
        self.assertEqual(sent.get_header("Anthropic-version"), "2026-10-21")
        self.assertEqual(body["model"], "configured-model-id")
        self.assertEqual(body["max_tokens"], 4096)
        self.assertEqual(body["messages"], [{"role": "user", "content": render_prompt(request)}])
        self.assertEqual(body["output_config"], {"format": {"type": "json_schema", "schema": provider_schema()},
                                                 "effort": "high"})
        self.assertEqual(set(body), {"model", "max_tokens", "messages", "output_config"})
        self.assertNotIn(KEY, sent.data.decode())

    def test_prompt_shows_inventory_outcome_ids_and_no_test_ids_or_labels(self):
        request = sample_request()
        text = render_prompt(request)
        for outcome in request["requirement"]["expectedOutcomes"]:
            self.assertIn(outcome["id"], text)
        for test_id in request["candidateTestIds"].values():
            self.assertNotIn(test_id, text)

    def test_golden_labels_never_reach_a_live_request(self):
        """The live adapter has no access to the labels; the body is the same whatever the labels say."""
        request = sample_request()
        self.assertNotIn("goldenLabelsSha256", adapter().identity())
        bodies = []
        for _ in range(2):
            transport = Transport(message("{}"))
            adapter(transport).adjudicate(request)
            bodies.append(transport.sent[0].data)
        self.assertEqual(bodies[0], bodies[1])
        golden = read_json(FIXTURE / "golden-labels.json")["requirements"][request["requirementId"]]
        for label in golden["labels"].values():
            if label.get("rationale"):
                self.assertNotIn(label["rationale"], bodies[0].decode())

    def test_provider_schema_drops_only_unsupported_constraints(self):
        schema = provider_schema()
        text = json.dumps(schema)
        for key in _UNSUPPORTED_SCHEMA_KEYS:
            self.assertNotIn(f'"{key}"', text)
        self.assertNotIn('"type": [', text)
        self.assertEqual(schema["required"], RESPONSE_SCHEMA["required"])
        self.assertFalse(schema["additionalProperties"])
        item = schema["properties"]["candidates"]["items"]
        self.assertFalse(item["additionalProperties"])
        self.assertEqual(item["properties"]["classification"], RESPONSE_SCHEMA["properties"]["candidates"]
                         ["items"]["properties"]["classification"])

    def test_response_metadata_and_completion(self):
        a = adapter(Transport(message('{"candidates": []}', usage={"input_tokens": 7, "output_tokens": 3,
                                                                     "server_tool_use": {"x": 1}})))
        response = a.adjudicate(sample_request())
        self.assertEqual(response.raw_text, '{"candidates": []}')  # thinking blocks are not part of the text
        self.assertEqual(response.model, "provider-model-snapshot")
        self.assertEqual(response.completion, "complete")
        self.assertEqual(response.metadata["requestId"], "req_test_1")
        self.assertEqual(response.metadata["usage"], {"input_tokens": 7, "output_tokens": 3})
        self.assertEqual(response.metadata["stopReason"], "end_turn")

    def test_truncated_refused_and_malformed_responses_are_marked(self):
        cases = [(message("{", stop_reason="max_tokens"), "truncated"),
                 (message("", stop_reason="refusal", extra={"stop_details": {"category": "cyber"}}), "refused"),
                 (message("{}", stop_reason="pause_turn"), "incomplete"),
                 (FakeResponse(b"<html>gateway</html>"), "malformed")]
        for response, completion in cases:
            with self.subTest(completion=completion):
                result = adapter(Transport(response)).adjudicate(sample_request())
                self.assertEqual(result.completion, completion)
        refused = adapter(Transport(cases[1][0])).adjudicate(sample_request())
        self.assertEqual(refused.metadata["refusalCategory"], "cyber")


class ErrorMappingTests(unittest.TestCase):
    def check(self, step, sent, pattern):
        with self.assertRaises(AdapterError) as ctx:
            adapter(Transport(step)).adjudicate(sample_request())
        self.assertIs(ctx.exception.request_sent, sent)
        self.assertRegex(str(ctx.exception), pattern)
        return ctx.exception

    def test_authentication_and_permission_errors_are_definitive(self):
        self.check(http_error(401, "authentication_error"), False, "HTTP 401 authentication failed")
        self.check(http_error(403, "permission_error"), False, "HTTP 403 permission denied")
        self.check(http_error(404, "not_found_error"), False, "HTTP 404 model or endpoint not found")
        self.check(http_error(400, "invalid_request_error"), False, "HTTP 400 request rejected")
        self.check(http_error(402, "billing_error"), False, "HTTP 402 billing error")

    def test_provider_failures_are_ambiguous(self):
        for status in (500, 502, 503, 504):
            with self.subTest(status=status):
                self.check(http_error(status), None, f"HTTP {status} provider error.*not resent automatically")

    def test_redirects_are_not_followed(self):
        """A followed redirect would forward the x-api-key header to another location."""
        self.check(http_error(307, "redirect"), False, "HTTP 307")
        import urllib.request
        from test_intelligence_matcher.anthropic_adapter import _NoRedirect, _default_opener
        opener = _default_opener().__self__
        redirects = [h for h in opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
        self.assertTrue(redirects)
        self.assertTrue(all(isinstance(h, _NoRedirect) for h in redirects))
        req = urllib.request.Request("https://api.invalid/v1/messages", data=b"{}", headers={"x-api-key": KEY})
        self.assertIsNone(_NoRedirect().redirect_request(req, None, 307, "x", {}, "https://elsewhere.invalid/"))

    def test_timeouts_and_network_failures(self):
        self.check(TimeoutError(), None, "timed out")
        self.check(urllib.error.URLError(TimeoutError()), None, "network failure")
        self.check(urllib.error.URLError(ConnectionRefusedError()), False, "network failure")
        self.check(urllib.error.URLError(socket.gaierror()), False, "network failure")
        self.check(ConnectionResetError(), None, "connection failure")
        self.check(FakeResponse(b"", read_error=TimeoutError()), None, "could not be read completely")
        self.check(ValueError("boom"), None, "unexpected adapter failure")

    def test_rate_limits_are_retried_within_bounds(self):
        sleeps: list = []
        transport = Transport(http_error(429, "rate_limit_error", headers={"retry-after": "7"}),
                              http_error(529, "overloaded_error", headers={"retry-after": "999"}),
                              message("{}"))
        response = adapter(transport, sleeps=sleeps).adjudicate(sample_request())
        self.assertEqual(response.metadata["rateLimitRetries"], 2)
        self.assertEqual(sleeps, [7.0, 60.0])  # retry-after honored, capped by max_retry_wait_seconds
        self.assertEqual(len(transport.sent), 3)

    def test_rate_limit_exhaustion_is_not_processed(self):
        transport = Transport(*[http_error(429, "rate_limit_error") for _ in range(3)])
        with self.assertRaises(AdapterError) as ctx:
            adapter(transport, table={**TABLE, "rate_limit_retries": 2}).adjudicate(sample_request())
        self.assertIs(ctx.exception.request_sent, False)
        self.assertIn("after 2 retries", str(ctx.exception))
        self.assertEqual(len(transport.sent), 3)

    def test_spend_limit_is_not_retried(self):
        transport = Transport(http_error(429, "rate_limit_error", code="enforced_spend_limit_reached"))
        with self.assertRaises(AdapterError) as ctx:
            adapter(transport).adjudicate(sample_request())
        self.assertIn("spend limit reached", str(ctx.exception))
        self.assertEqual(len(transport.sent), 1)

    def test_credentials_are_redacted_from_errors(self):
        error = self.check(http_error(401, "authentication_error", message_text=f"bad key {KEY}"), False, "401")
        self.assertNotIn(KEY, str(error))
        self.assertIn(REDACTED, str(error))
        error = self.check(RuntimeError(f"leak {KEY}"), None, "unexpected")
        self.assertNotIn(KEY, str(error))


class LiveRunTests(unittest.TestCase):
    """The engine with the real adapter over a mocked transport."""

    def setUp(self):
        self.ws = Workspace(self)
        (self.ws.dir / "profile.toml").write_text(LIVE_PROFILE, encoding="utf-8")
        self.golden = self.ws.dir / "golden-labels.json"

    def harness(self, *steps, default="golden", table=None):
        transport = Transport(*steps, default=golden_text(self.golden) if default == "golden" else default)
        return Harness(adapter(transport, table=table), transport), transport

    def run_live(self, harness, name="live", **kwargs):
        return execute_run(self.ws.profile, run_name=name, adjudicator=harness, live=True, **kwargs)

    def report(self, name="live"):
        return read_json(self.ws.run_dir(name) / "report.json")

    def verdicts(self, name="live"):
        return {r["requirementId"]: r["verdict"] for r in self.report(name)["results"]}

    def test_live_mode_is_never_implicit(self):
        h, transport = self.harness()
        outcome = execute_run(self.ws.profile, run_name="live", adjudicator=h)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("--live", outcome.message)
        self.assertEqual(transport.sent, [])
        self.assertFalse(self.ws.run_dir("live").exists())

    def test_live_flag_is_refused_for_golden_replay(self):
        ws = Workspace(self)
        outcome = execute_run(ws.profile, run_name="g", live=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("not a live adapter", outcome.message)
        self.assertFalse(ws.run_dir("g").exists())

    def test_cli_requires_the_live_flag(self):
        from test_intelligence_matcher import cli

        profile = str(self.ws.dir / "profile.toml")
        with mock.patch.dict("os.environ", {}, clear=True), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(cli.main(["run", "--profile", profile, "--run-name", "c"]), EXIT_FAILURE)
            self.assertIn("start the run with --live", err.getvalue())
            self.assertEqual(cli.main(["run", "--profile", profile, "--run-name", "c", "--live"]), EXIT_FAILURE)
            self.assertIn("TIM_TEST_API_KEY is not set", err.getvalue())
        self.assertFalse(self.ws.run_dir("c").exists())

    def test_live_run_without_credentials_stops_before_any_run_state(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            outcome = execute_run(self.ws.profile, run_name="live", live=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("TIM_TEST_API_KEY is not set", outcome.message)
        self.assertFalse(self.ws.run_dir("live").exists())

    def test_successful_live_run_records_receipts_and_usage(self):
        h, transport = self.harness()
        outcome = self.run_live(h)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
        self.assertEqual(self.verdicts(), EXPECTED["verdicts"])
        calls = len(transport.sent)
        receipt = read_json(self.ws.run_dir("live") / "receipts" / "0001.json")
        self.assertEqual(receipt["schemaVersion"], "receipt/2")
        self.assertEqual(receipt["completion"], "complete")
        self.assertEqual(receipt["model"], "provider-model-snapshot")
        self.assertEqual(receipt["metadata"]["requestId"], "req_test_1")
        report = self.report()
        usage = report["run"]["usage"]
        self.assertEqual(usage["responses"], calls)
        self.assertEqual(usage["input_tokens"], 1000 * calls)
        self.assertEqual(usage["output_tokens"], 200 * calls)
        self.assertEqual(usage["models"], ["provider-model-snapshot"])
        self.assertEqual(report["run"]["configuredModel"], "configured-model-id")
        row = report["results"][0]
        self.assertEqual(row["adjudication"]["requestId"], "req_test_1")
        self.assertNotIn(KEY, files_text(self.ws.run_dir("live")))

    def test_invalid_responses_are_indeterminate_and_not_resent(self):
        first = sample_request()
        label = first["candidates"][0]["label"]
        bad = {
            "invalid JSON": "{not json",
            "schema violation": json.dumps({"candidates": [], "coverageUncertainty": None, "extra": 1}),
            "outcome list defined": json.dumps({"candidates": [], "coverageUncertainty": None,
                                                "expectedOutcomes": ["is signed in"]}),
            "unknown outcome ID": None,
            "missing outcome ID": None,
            "unsupported full": None,
        }
        golden = json.loads(GoldenReplayAdjudicator(FIXTURE / "golden-labels.json").adjudicate(first).raw_text)
        full = next(c for c in golden["candidates"] if c["classification"] == "full")

        def variant(change):
            data = json.loads(json.dumps(golden))
            item = next(c for c in data["candidates"] if c["label"] == full["label"])
            change(item)
            return json.dumps(data)

        bad["unknown outcome ID"] = variant(lambda c: c["outcomeEvidence"][0].update(outcomeId="out-9"))
        bad["missing outcome ID"] = variant(lambda c: c["outcomeEvidence"].pop())
        bad["unsupported full"] = variant(lambda c: c["outcomeEvidence"][0].update(assertionQuote="the dashboard"
                                                                                   " is shown"))
        self.assertTrue(label)
        for name, text in bad.items():
            with self.subTest(case=name):
                run_name = "bad-" + name.replace(" ", "-")
                h, transport = self.harness(message(text))
                self.run_live(h, name=run_name, requirement_ids=[first["requirementId"]])
                row = self.report(run_name)["results"][0]
                self.assertEqual(row["verdict"], "indeterminate")
                self.assertEqual(row["reasons"][0], "invalid-response")
                self.assertEqual(len(transport.sent), 1)
                again = self.run_live(h, name=run_name, resume=True, requirement_ids=[first["requirementId"]])
                self.assertNotEqual(again.exit_code, EXIT_FAILURE)
                self.assertEqual(len(transport.sent), 1)

    def test_valid_but_truncated_or_refused_output_is_never_trusted(self):
        rid = sample_request()["requirementId"]
        valid = GoldenReplayAdjudicator(FIXTURE / "golden-labels.json").adjudicate(sample_request()).raw_text
        for stop in ("max_tokens", "refusal"):
            with self.subTest(stop=stop):
                h, _ = self.harness(message(valid, stop_reason=stop))
                self.run_live(h, name=f"stop-{stop.replace('_', '-')}", requirement_ids=[rid])
                row = self.report(f"stop-{stop.replace('_', '-')}")["results"][0]
                self.assertEqual(row["verdict"], "indeterminate")
                self.assertTrue(row["reasons"][1].startswith("response-not-complete"))
                self.assertEqual(row["adjudication"]["stopReason"], stop)

    def test_definitive_failure_is_retried_on_resume(self):
        h, transport = self.harness(http_error(401, "authentication_error", message_text=f"key {KEY} invalid"))
        outcome = self.run_live(h)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("HTTP 401", outcome.message)
        checkpoint = read_json(self.ws.run_dir("live") / "checkpoint.json")
        failed = [e for e in checkpoint["entries"].values() if e["state"] == "failed"]
        self.assertEqual([e["failureSent"] for e in failed], [False])
        self.assertNotIn(KEY, files_text(self.ws.run_dir("live")))
        outcome = self.run_live(h, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
        self.assertEqual(self.verdicts(), EXPECTED["verdicts"])

    def test_ambiguous_failures_are_not_resent_without_authorization(self):
        for name, step in (("timeout", TimeoutError()), ("server", http_error(500)),
                           ("reset", ConnectionResetError())):
            with self.subTest(failure=name):
                run_name = f"amb-{name}"
                h, transport = self.harness(step)
                self.assertEqual(self.run_live(h, name=run_name).exit_code, EXIT_FAILURE)
                self.assertEqual(len(transport.sent), 1)
                outcome = self.run_live(h, name=run_name, resume=True)
                self.assertEqual(outcome.exit_code, EXIT_FAILURE)
                self.assertIn("--retry-interrupted", outcome.message)
                self.assertEqual(len(transport.sent), 1)
                outcome = self.run_live(h, name=run_name, resume=True, retry_interrupted=True)
                self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
                self.assertEqual(self.verdicts(run_name), EXPECTED["verdicts"])
                first = read_json(self.ws.run_dir(run_name) / "checkpoint.json")["entries"]
                self.assertEqual(min(e["attempts"] for e in first.values() if e["attempts"]), 1)
                self.assertEqual(max(e["attempts"] for e in first.values()), 2)

    def test_interrupted_request_is_not_resent(self):
        h, transport = self.harness(SimulatedCrash())
        with self.assertRaises(SimulatedCrash):
            self.run_live(h)
        entries = read_json(self.ws.run_dir("live") / "checkpoint.json")["entries"]
        self.assertEqual([e["state"] for e in entries.values()].count("in_flight"), 1)
        outcome = self.run_live(h, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertEqual(len(transport.sent), 1)

    def test_response_persisted_before_validation_survives_a_crash(self):
        h, transport = self.harness()
        original = run_module.validate_response
        calls = {"n": 0}

        def crash_once(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise SimulatedCrash()
            return original(*args, **kwargs)

        with mock.patch.object(run_module, "validate_response", crash_once), self.assertRaises(SimulatedCrash):
            self.run_live(h)
        self.assertEqual(len(transport.sent), 1)
        self.assertTrue((self.ws.run_dir("live") / "receipts" / "0001.json").exists())
        self.assertEqual(self.run_live(h, resume=True).exit_code, EXIT_ATTENTION)
        self.assertEqual(self.verdicts(), EXPECTED["verdicts"])
        log = (self.ws.run_dir("live") / "run.log").read_text(encoding="utf-8")
        self.assertIn("validate stored receipt", log)
        self.assertEqual(len(transport.sent), self.report()["run"]["usage"]["responses"])

    def test_stored_receipt_in_another_format_is_refused(self):
        h, transport = self.harness()

        def crash(*args, **kwargs):
            raise SimulatedCrash()

        with mock.patch.object(run_module, "validate_response", crash), self.assertRaises(SimulatedCrash):
            self.run_live(h)
        receipt_path = self.ws.run_dir("live") / "receipts" / "0001.json"
        receipt = read_json(receipt_path)
        receipt["schemaVersion"] = "receipt/1"
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        outcome = self.run_live(h, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("incompatible run", outcome.message)
        self.assertEqual(len(transport.sent), 1)

    def test_call_limit_pauses_and_resume_continues(self):
        h, transport = self.harness()
        outcome = self.run_live(h, max_new=3)
        self.assertEqual(outcome.exit_code, EXIT_ATTENTION)
        self.assertIn("after 3 call(s)", outcome.message)
        self.assertEqual(len(transport.sent), 3)
        while "paused" in outcome.message:
            outcome = self.run_live(h, resume=True, max_new=3)
        self.assertEqual(self.verdicts(), EXPECTED["verdicts"])

    def test_profile_call_limit_applies(self):
        (self.ws.dir / "profile.toml").write_text(
            LIVE_PROFILE.replace("max_calls_per_invocation = 50", "max_calls_per_invocation = 2"), encoding="utf-8")
        h, transport = self.harness()
        outcome = self.run_live(h, max_new=5)
        self.assertIn("after 2 call(s)", outcome.message)
        self.assertEqual(len(transport.sent), 2)

    def test_changed_model_blocks_resume(self):
        h, _ = self.harness()
        self.run_live(h, max_new=1)
        h2, transport = self.harness(table={**TABLE, "model": "another-model-id"})
        outcome = self.run_live(h2, resume=True)
        self.assertEqual(outcome.exit_code, EXIT_FAILURE)
        self.assertIn("adjudicator", outcome.message)
        self.assertEqual(transport.sent, [])

    def test_operational_settings_do_not_change_identity(self):
        a = adapter(table={**TABLE, "timeout_seconds": 30, "rate_limit_retries": 0, "max_retry_wait_seconds": 1})
        self.assertEqual(a.identity(), adapter().identity())


class IsolationTests(unittest.TestCase):
    def test_provider_module_is_loaded_only_for_a_live_adapter(self):
        code = ("import sys; from test_intelligence_matcher import cli, run, evaluation; "
                "from test_intelligence_matcher.config import load_profile; "
                "from test_intelligence_matcher.adjudicators import create_adjudicator; "
                f"create_adjudicator(load_profile(r'{FIXTURE / 'profile.toml'}').matcher); "
                "print('test_intelligence_matcher.anthropic_adapter' in sys.modules)")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "False")

    def test_provider_details_stay_in_the_adapter_module(self):
        package = ROOT / "test_intelligence_matcher"
        allowed = {"anthropic_adapter.py", "adjudicators.py", "config.py"}
        for path in package.glob("*.py"):
            text = path.read_text(encoding="utf-8").lower()
            with self.subTest(module=path.name):
                if path.name not in allowed:
                    self.assertNotIn("anthropic", text)
                for marker in ("x-api-key", "api.anthropic.com", "anthropic-version", "stop_reason"):
                    if path.name != "anthropic_adapter.py":
                        self.assertNotIn(marker, text)


if __name__ == "__main__":
    unittest.main()
