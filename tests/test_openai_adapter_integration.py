"""Offline Responses boundary; all HTTP is synthetic and network is denied."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from decimal import Decimal
import socket
from threading import Event
from time import monotonic, sleep, time
from types import SimpleNamespace

import httpx2
from jsonschema import Draft202012Validator
import pytest

from ai_bazis.ai_read_only import ReadOnlyAssistant
from ai_bazis.ai_read_only.contracts import Message, ModelRequest
from ai_bazis.ai_read_only.openai_adapter import (
    AdapterConfig, AdapterError, ApprovedKnowledge, CachePrivacyApproval, ModelProfile,
    OfflineTransport, OpenAIAdapter, PricingConfig, RuntimeAuth, SOL_PROFILE, wire_schema,
)
from ai_bazis.ai_read_only.tools import IDENTITY_FIELDS
from test_ai_read_only_integration import ScriptedClient, finish, parameter, proposal, tool
from test_natural_conversation_integration import offer, plan, prose, question


@pytest.fixture(autouse=True)
def deny_network(monkeypatch):
    original_connect = socket.socket.connect
    def denied(*args, **kwargs):
        raise AssertionError("External network forbidden in offline acceptance")
    def connect(sock, address):
        # Windows asyncio creates a local socketpair for its own wakeup pipe.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return original_connect(sock, address)
        return denied()
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


def request(**changes):
    return replace(ModelRequest("approved-policy", (Message("user", "Цена PF-0042"),),
                                (), {}, {}, 4), **changes)


def wire(value):
    """Fixture translation: explicit absence in local fixture becomes wire null."""
    value = deepcopy(value)
    if "action" not in value:
        return value
    value.setdefault("answer_fields", [])
    action = value["action"]
    if action["kind"] == "tool" and action["name"] in ("search_products", "get_catalog_options"):
        args = action["arguments"]
        if "filters" in args:
            args["filters"] = {f: args["filters"].get(f) for f in IDENTITY_FIELDS}
        for k in ("code", "filters", "limit") if action["name"] == "search_products" else ("filters", "fields", "limit"):
            args.setdefault(k, None)
    return value


def envelope(value=None, **changes):
    result = {"id": "resp_synthetic", "object": "response", "created_at": 0,
        "model": "gpt-6.1-sol", "status": "completed", "error": None,
        "incomplete_details": None, "service_tier": "default",
        "output": [{"id": "msg_synthetic", "type": "message", "role": "assistant",
                    "status": "completed", "content": [{"type": "output_text", "annotations": [],
                        "text": json.dumps(value or wire(proposal("clarify", {
                            "kind": "clarify", "fields": ["identity"], "reason": "missing"})), ensure_ascii=False)}]}],
        "usage": {"input_tokens": 100, "output_tokens": 30, "total_tokens": 130,
                  "input_tokens_details": {"cached_tokens": 20, "cache_write_tokens": 10},
                  "output_tokens_details": {"reasoning_tokens": 12}}}
    result.update(changes)
    return result


class MockHTTP(OfflineTransport):
    def __init__(self, handler, calls, resources):
        self.handler, self.calls = handler, calls
        self.closed = False
        resources.append(self)

    async def handle_async_request(self, req):
        payload = json.loads(req.content)
        self.calls.append(payload)
        assert req.method == "POST" and str(req.url) == "https://api.openai.com/v1/responses"
        assert req.headers["authorization"] == "Bearer offline-synthetic"
        result = self.handler(payload)
        if asyncio.iscoroutine(result):
            result = await result
        if isinstance(result, httpx2.Response):
            return result
        return httpx2.Response(200, json=result)

    async def aclose(self):
        self.closed = True


def adapter(handler=lambda _: envelope(), **kwargs):
    calls, resources = [], []
    client = OpenAIAdapter(transport_factory=lambda: MockHTTP(handler, calls, resources), **kwargs)
    return client, calls, resources


def scripted(*steps, model="gpt-6.1-sol", **kwargs):
    def handler(payload):
        dynamic = json.loads(payload["input"])
        req = SimpleNamespace(**dynamic)
        stage = "composition" if "composition" in payload["text"]["format"]["name"] else "interpretation"
        req.stage = stage
        value = steps[len(calls)-1]
        value = value(req) if callable(value) else value
        return envelope(wire(value), model=model)
    client, calls, resources = adapter(handler, **kwargs)
    return client, calls, resources


def test_worker_preserves_timeout_classification(actual):
    result = ReadOnlyAssistant(actual, ScriptedClient(TimeoutError("private"))).answer(
        [{"role": "user", "content": "Цена PF-0042"}])
    assert result.outcome == "cannot_answer"
    assert result.error["reason"] == "timeout"


def test_worker_sanitizes_other_errors(actual):
    result = ReadOnlyAssistant(actual, ScriptedClient(ValueError("private"))).answer(
        [{"role": "user", "content": "Цена PF-0042"}])
    assert result.error["reason"] == "model_error"
    assert "private" not in str(result.to_dict())


@pytest.mark.parametrize("language,text", [("ru", "Цена PF-0042"), ("kk", "PF-0042 бағасы")])
def test_real_adapter_public_flow_source_facts_and_strict_requests(actual, language, text):
    client, calls, resources = scripted(
        tool("price", "get_price", {"code": "PF-0042"}, [parameter(text, "code", "PF-0042")], language),
        finish(language=language), lambda req: {**offer(req), "language": language})
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
    assert result.outcome == "answered" and result.selected_codes == ("PF-0042",)
    assert result.facts[0]["price"] == "3150" and result.facts[0]["unit"] == "м²"
    assert "3150" in result.answer and "м²" in result.answer
    assert result.trace.composition_mode == "natural" and result.language == language
    assert "под заказ" not in result.answer.lower()
    assert len(calls) == 3 and all(r.closed for r in resources)
    assert len(client.collector.snapshot()) == 3
    for payload in calls:
        assert payload["model"] == "gpt-6.1-sol" and payload["reasoning"] == {"effort": "medium"}
        assert payload["store"] is False and payload["background"] is False
        assert payload["max_output_tokens"] == 4096 and payload["service_tier"] == "default"
        assert payload["text"]["format"]["strict"] is True
        assert not set(payload) & {"tools", "previous_response_id", "conversation", "prompt_cache_options", "temperature"}
        Draft202012Validator.check_schema(payload["text"]["format"]["schema"])


def test_adapter_product_warnings_and_clarification_unchanged(actual):
    text = "Характеристики MT-0003"
    client, _, _ = scripted(tool("product", "get_product", {"code": "MT-0003"},
        [parameter(text, "code", "MT-0003")]), finish("product", "product"),
        lambda req: plan(*({"type": "fact", "ref": f["ref"]} for f in req.allowed_fact_refs)))
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
    assert result.outcome == "answered" and "1,1" in result.answer and "1,18" in result.answer
    assert result.facts[0]["warnings"] == next(p for p in actual.records if p.code == "MT-0003").to_dict()["warnings"]
    text = "Цена VE-0020"
    client, _, _ = scripted(tool("price", "get_price", {"code": "VE-0020"},
        [parameter(text, "code", "VE-0020")]), finish(), offer)
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
    product = next(p for p in actual.records if p.code == "VE-0020")
    assert product.warnings and result.outcome == "answered"
    assert all(w in result.answer for w in product.warnings)
    text = "Цена Профлист C20"
    client, _, _ = scripted(tool("price", "search_products", {"filters": {"category": "Профлист", "profile": "C20"}},
        [parameter(text, "category", "Профлист"), parameter(text, "profile", "C20")]), question)
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
    assert result.outcome == "needs_clarification" and not result.selected_codes and not result.facts
    assert result.trace.composition_mode == "natural"


def test_nullable_arguments_preserve_offsets_and_local_limits():
    text = "PF-0042 бағасы"
    value = wire(tool("price", "search_products", {"code": "PF-0042"}, [parameter(text, "code", "PF-0042")], "kk"))
    client, _, _ = adapter(lambda _: envelope(value))
    result = client.propose(request(messages=(Message("user", text),)))
    assert result.action["arguments"] == {"code": "PF-0042"}
    assert result.parameters[0].evidence[0].start == 0 and result.parameters[0].evidence[0].end == 7
    value["action"]["arguments"]["filters"] = {f: None for f in IDENTITY_FIELDS}
    with pytest.raises(AdapterError, match="invalid_schema"):
        client.propose(request(messages=(Message("user", text),)))
    value["action"]["arguments"]["filters"] = None
    value["action"]["arguments"]["limit"] = 11
    with pytest.raises(AdapterError, match="invalid_schema"):
        client.propose(request(messages=(Message("user", text),)))


@pytest.mark.parametrize("mutation,category", [
    (lambda e: e.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"}), "incomplete"),
    (lambda e: e.update(status="failed", error={"code": "content_filter"}), "provider_status"),
    (lambda e: e.update(output=[]), "empty_output"),
    (lambda e: e["output"][0].update(status="in_progress"), "unexpected_output"),
    (lambda e: e["output"][0].update(content=[{"type": "refusal", "refusal": "private"}]), "refusal"),
    (lambda e: e["output"].append({"type": "function_call", "name": "get_price"}), "unexpected_output"),
    (lambda e: e["output"][0]["content"][0].update(text='{"language":'), "invalid_json"),
    (lambda e: e["output"][0]["content"][0].update(text='{"language":"ru","language":"kk"}'), "invalid_json"),
    (lambda e: e["output"][0]["content"][0].update(text='{"x":NaN}'), "invalid_json"),
    (lambda e: e["output"][0]["content"][0].update(text='{"extra":1}'), "invalid_schema"),
    (lambda e: e.update(model="unapproved-model"), "model_mismatch"),
])
def test_provider_outputs_fail_closed_no_salvage_or_retry(actual, mutation, category):
    e = envelope()
    mutation(e)
    client, calls, resources = adapter(lambda _: e)
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": "Цена PF-0042"}])
    assert result.outcome == "cannot_answer" and result.error["reason"] == "model_error"
    assert not result.selected_codes and not result.facts and len(calls) == 1
    assert all(r.closed for r in resources)
    assert client.collector.snapshot()[0].failure == category
    assert not [c for c in result.trace.calls if c.get("state") == "executed"]


@pytest.mark.parametrize("status,code,category", [(401, "invalid_api_key", "authentication"),
    (403, "denied", "permission"), (429, "insufficient_quota", "quota"),
    (429, "rate_limit", "rate_limit"), (500, "server_error", "server"), (503, "server_error", "server")])
def test_sdk_http_errors_sanitized_and_zero_retries(actual, status, code, category):
    client, calls, resources = adapter(lambda _: httpx2.Response(status,
        json={"error": {"code": code, "message": "synthetic-secret C:\\private"}}))
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": "Цена PF-0042"}])
    assert result.error["reason"] == "model_error" and len(calls) == 1
    assert client.collector.snapshot()[0].failure == category
    assert "synthetic-secret" not in str(result.to_dict()) + str(client.collector.snapshot())
    assert all(r.closed for r in resources)


def test_transport_error_and_default_network_denial():
    def failure(_):
        raise httpx2.ConnectError("synthetic-secret")
    client, calls, resources = adapter(failure)
    with pytest.raises(AdapterError, match="transport"):
        client.propose(request())
    assert len(calls) == 1 and resources[0].closed
    with pytest.raises(AdapterError, match="network_denied"):
        OpenAIAdapter().propose(request())
    unsafe = OpenAIAdapter(transport_factory=httpx2.AsyncHTTPTransport)
    with pytest.raises(AdapterError, match="network_denied"):
        unsafe.propose(request())


@pytest.mark.parametrize("bad", [
    lambda v: v.update(language="en"),
    lambda v: v.update(answer_fields=["price", "price"]),
    lambda v: v["action"].update(name="write_catalog"),
    lambda v: v["action"]["arguments"].update(price="1"),
    lambda v: v["parameters"][0]["evidence"][0].update(start=True),
    lambda v: v["parameters"][0]["evidence"][0].update(quote="FORGED"),
    lambda v: v["parameters"][0]["mapping"].update(candidates=[]),
])
def test_wire_and_internal_validators_both_reject_corruption(bad):
    v = wire(tool("price", "get_price", {"code": "PF-0042"}, [parameter("Цена PF-0042", "code", "PF-0042")]))
    bad(v)
    client, calls, _ = adapter(lambda _: envelope(v))
    with pytest.raises(AdapterError):
        client.propose(request())
    assert len(calls) == 1


def test_invented_sku_unauthorized_selection_and_forged_result_ref(actual):
    text = "Цена PF-0042"
    for bad in (tool("price", "get_price", {"code": "PF-9999"}),
                proposal("price", {"kind": "finish", "tool_result_id": "forged", "view": "price"})):
        client, _, _ = scripted(bad, question)
        result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
        assert result.outcome in ("cannot_answer", "needs_clarification")
        assert not result.selected_codes and not result.facts
        assert not [c for c in result.trace.calls if c.get("name") == "get_price" and c.get("state") == "executed"]


@pytest.mark.parametrize("composition", [
    lambda _: plan({"type": "fact", "ref": "forged"}),
    lambda _: plan({"type": "clarification", "question_ref": "forged", "parts": [{"type": "text", "text": "Уточните."}]}),
    lambda req: offer(req, "Цена 1 ₸. FORGED-1."),
    lambda req: offer(req, "C:\\private\\customer.txt"),
    lambda req: offer(req, "sk-synthetic-secret-token"),
    lambda req: offer(req, "continuation_handle private-context"),
])
def test_composition_rejects_wrong_price_identity_refs_and_private_text(actual, composition):
    text = "Цена PF-0042"
    client, calls, _ = scripted(tool("price", "get_price", {"code": "PF-0042"},
        [parameter(text, "code", "PF-0042")]), finish(), composition)
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
    assert result.outcome == "answered" and result.selected_codes == ("PF-0042",)
    assert "3150" in result.answer and result.trace.composition_mode == "fallback"
    assert not any(s in result.answer for s in ("FORGED", "C:\\", "sk-", "continuation_handle"))
    assert len(calls) == 3


def test_usage_disjoint_cache_accounting_reasoning_counted_once():
    client, _, _ = adapter()
    client.propose(request())
    metrics = client.collector.snapshot()[0]
    assert metrics.uncached_input_tokens == 70 and metrics.reasoning_output_tokens == 12
    assert type(metrics.estimated_cost_usd) is Decimal
    assert metrics.estimated_cost_usd == Decimal("0.000467")
    # Even rejected/incomplete generations retain final available usage.
    client, _, _ = adapter(lambda _: envelope(status="incomplete"))
    with pytest.raises(AdapterError):
        client.propose(request())
    assert client.collector.snapshot()[0].estimated_cost_usd is not None


@pytest.mark.parametrize("mutation", [
    lambda e: e.update(usage=None), lambda e: e.update(usage={}),
    lambda e: e["usage"].update(input_tokens=True),
    lambda e: e["usage"].update(total_tokens=999),
    lambda e: e["usage"]["input_tokens_details"].update(cached_tokens=95, cache_write_tokens=10),
    lambda e: e["usage"]["input_tokens_details"].pop("cache_write_tokens"),
    lambda e: e["usage"]["output_tokens_details"].update(reasoning_tokens=31),
    lambda e: e.update(service_tier="priority"),
    lambda e: e["usage"].update(input_tokens=272001, total_tokens=272031),
])
def test_missing_or_invalid_usage_never_becomes_zero_cost(mutation):
    e = envelope()
    mutation(e)
    client, _, _ = adapter(lambda _: e)
    client.propose(request())
    assert client.collector.snapshot()[0].estimated_cost_usd is None


@pytest.mark.parametrize("changes", [{"model": "unknown"}, {"reasoning_effort": "none"},
    {"interpretation_tokens": True}, {"composition_tokens": 128001}, {"prompt_version": "unknown"},
    {"schema_version": "unknown"}, {"service_tier": "auto"}, {"knowledge_reference": "unapproved"}])
def test_invalid_configuration_rejected_before_io(changes):
    with pytest.raises(AdapterError):
        adapter(config=replace(AdapterConfig(), **changes))


def test_live_requires_external_auth_and_explicit_privacy_no_key_probe():
    with pytest.raises(AdapterError, match="privacy"):
        OpenAIAdapter(offline=False)
    auth = RuntimeAuth("synthetic-private-key", "synthetic-project", "synthetic-org")
    with pytest.raises(AdapterError, match="privacy"):
        OpenAIAdapter(offline=False, auth=auth)
    assert "synthetic-private-key" not in repr(auth)
    with pytest.raises(AdapterError, match="configuration"):
        OpenAIAdapter(auth=auth)
    # Approval alone cannot activate an unreviewed/undersized reusable prefix.
    with pytest.raises(AdapterError, match="cache_deferred"):
        adapter(privacy=CachePrivacyApproval("synthetic-owner-decision"))


def test_schema_change_to_unsupported_subset_is_rejected_before_io():
    client, calls, _ = adapter()
    client._schemas["interpretation"]["oneOf"] = []  # Error injection, never a runtime configuration.
    with pytest.raises(AdapterError, match="schema"):
        client.propose(request())
    assert not calls


class SlowBody(httpx2.AsyncByteStream):
    def __init__(self, *, trickle=False, slowclose=False):
        self.trickle, self.closed, self.cancelled, self.chunks = trickle, False, False, 0
        self.slowclose = slowclose

    async def __aiter__(self):
        try:
            while True:
                await asyncio.sleep(.02 if self.trickle else 10)
                self.chunks += 1
                yield b" "
        except asyncio.CancelledError:
            self.cancelled = True
            raise

    async def aclose(self):
        try:
            if self.slowclose:
                await asyncio.sleep(10)
        finally:
            self.closed = True


@pytest.mark.parametrize("kind", ["connect", "body", "trickle", "body-close"])
def test_absolute_deadline_stops_request_activity(kind):
    body = SlowBody(trickle=kind == "trickle", slowclose=kind == "body-close")
    stopped = Event()
    async def handler(_):
        if kind == "connect":
            try:
                await asyncio.sleep(10)
            finally:
                stopped.set()
        return httpx2.Response(200, stream=body)
    client, calls, resources = adapter(handler)
    started = monotonic()
    with pytest.raises(TimeoutError):
        client.propose(request(timeout_seconds=.5))
    assert monotonic()-started < 1.5 and len(calls) == 1 and resources[0].closed
    if kind == "connect":
        assert stopped.is_set()
    else:
        assert body.closed
        if kind in ("body", "body-close"):
            assert body.cancelled
        chunks = body.chunks
        sleep(.04)
        assert body.chunks == chunks
    assert client.collector.snapshot()[0].failure == "timeout"


def test_precancel_and_concurrent_cancellation_isolation():
    event, entered, stopped = Event(), Event(), Event()
    async def handler(payload):
        if json.loads(payload["input"])["messages"][0]["content"] == "slow":
            entered.set()
            try:
                await asyncio.sleep(10)
            finally:
                stopped.set()
        return envelope()
    client, calls, resources = adapter(handler)
    event.set()
    with pytest.raises(AdapterError, match="cancelled"):
        client.propose(request(cancellation=event))
    assert not calls
    event.clear()
    slow = request(messages=(Message("user", "slow"),), cancellation=event)
    independent = client.with_config(client.config)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(client.propose, slow)
        assert entered.wait(2)
        success = pool.submit(independent.propose, request())
        event.set()
        with pytest.raises(AdapterError, match="cancelled"):
            future.result(2)
        assert success.result(2).intent == "clarify"
    assert stopped.is_set() and len(calls) == 2 and all(r.closed for r in resources)
    assert [m.failure for m in client.collector.snapshot()] == ["cancelled", "cancelled"]
    assert len(independent.collector.snapshot()) == 1 and independent.collector.snapshot()[0].failure is None


def test_late_response_discarded_no_additional_business_read(actual, monkeypatch):
    from ai_bazis.ai_read_only import orchestrator
    monkeypatch.setattr(orchestrator, "MODEL_TIMEOUT", .5)
    async def handler(_):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            # Simulated late completion that ignores cancellation once.
            await asyncio.sleep(.01)
            return envelope(wire(tool("price", "get_price", {"code": "PF-0042"},
                [parameter("Цена PF-0042", "code", "PF-0042")])))
    client, calls, resources = adapter(handler)
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": "Цена PF-0042"}])
    sleep(.08)
    assert result.outcome == "cannot_answer" and result.error["reason"] == "timeout"
    assert len(calls) == 1 and resources[0].closed
    assert not [c for c in result.trace.calls if c.get("state") == "executed"]


def test_model_switch_rollback_approved_knowledge_and_authority(actual):
    text = "Цена PF-0042"
    guidance = "Вежливо отвечайте. Пример ошибки: цена 1 ₸; это не факт каталога."
    knowledge = ApprovedKnowledge("reviewed-wording-v1", guidance, hashlib.sha256(guidance.encode()).hexdigest(),
                                 "synthetic-independent-review", time()+3600)
    profiles = (SOL_PROFILE, ModelProfile("synthetic-compatible-v2", "synthetic-review"))
    base = replace(AdapterConfig(), knowledge_reference=knowledge.reference)
    def handler(payload):
        dynamic = SimpleNamespace(**json.loads(payload["input"]))
        if "composition" in payload["text"]["format"]["name"]:
            value = offer(dynamic)
        elif dynamic.prior_tool_results:
            value = finish()(dynamic)
        else:
            value = tool("price", "get_price", {"code": "PF-0042"}, [parameter(text, "code", "PF-0042")])
        return envelope(wire(value), model=payload["model"])
    first, calls, _ = adapter(handler, config=base, profiles=profiles, knowledge=knowledge)
    second = first.with_config(replace(base, model="synthetic-compatible-v2"), knowledge=knowledge)
    rollback = second.with_config(base, knowledge=knowledge)
    for client in (first, second, rollback):
        result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
        assert result.outcome == "answered" and result.selected_codes == ("PF-0042",)
        assert "3150" in result.answer and result.facts[0]["price"] == "3150"
        assert len(client.collector.snapshot()) == 3
    assert rollback.config == first.config and rollback.pricing == first.pricing
    assert rollback._knowledge == first._knowledge
    assert [c["model"] for c in calls] == [base.model]*3 + [second.config.model]*3 + [base.model]*3
    assert second.collector.snapshot()[0].estimated_cost_usd is None  # No invented price for future model.
    for bad in (replace(knowledge, status="proposed"), replace(knowledge, valid_until=time()-1),
                replace(knowledge, sha256="forged"), replace(knowledge, approval_reference="")):
        with pytest.raises(AdapterError, match="knowledge"):
            first.with_config(base, knowledge=bad)


def test_validator_mutation_is_detected(monkeypatch):
    """Test-the-tests: intentionally bypass schema acceptance, oracle must turn red."""
    import ai_bazis.ai_read_only.openai_adapter as boundary
    value = wire(proposal("clarify", {"kind": "clarify", "fields": ["identity"], "reason": "missing"}))
    value["invented_price"] = "1"
    client, _, _ = adapter(lambda _: envelope(value))
    def oracle():
        with pytest.raises(AdapterError, match="invalid_schema"):
            client.propose(request())
    oracle()
    with monkeypatch.context() as patch:
        patch.setattr(boundary, "normalize_wire", lambda *args: proposal("clarify", {
            "kind": "clarify", "fields": ["identity"], "reason": "missing"}))
        with pytest.raises(BaseException, match="DID NOT RAISE"):
            oracle()  # Deliberately RED; captured so the repaired suite stays GREEN.
    oracle()


def test_sdk_ambient_headers_cannot_override_request_identity(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-env-key")
    monkeypatch.setenv("OPENAI_ADMIN_KEY", "synthetic-env-admin")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "synthetic-env-project")
    monkeypatch.setenv("OPENAI_ORG_ID", "synthetic-env-org")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "Authorization: Bearer synthetic-env-secret\n"
                       "OpenAI-Project: synthetic-env-project\nOpenAI-Organization: synthetic-env-org\n"
                       "X-Private: synthetic-env-secret")
    def inspect_headers(payload):
        return envelope()
    calls, resources = [], []
    class InspectHTTP(MockHTTP):
        async def handle_async_request(self, req):
            assert req.headers["openai-project"] == "offline"
            assert req.headers["openai-organization"] == "offline"
            assert "x-private" not in req.headers
            assert "synthetic-env" not in str(req.headers)
            return await super().handle_async_request(req)
    client = OpenAIAdapter(transport_factory=lambda: InspectHTTP(inspect_headers, calls, resources))
    client.propose(request())
    assert len(calls) == 1 and "synthetic-env" not in str(client.collector.snapshot())


def test_slow_cooperative_cleanup_is_interrupted_after_deadline():
    entered, closed = Event(), Event()
    class SlowClose(OfflineTransport):
        async def handle_async_request(self, req):
            entered.set()
            await asyncio.sleep(10)
        async def aclose(self):
            try:
                await asyncio.sleep(10)
            finally:
                closed.set()
    client = OpenAIAdapter(transport_factory=SlowClose)
    start = monotonic()
    with pytest.raises(TimeoutError):
        client.propose(request(timeout_seconds=.5))
    assert entered.is_set() and closed.is_set() and monotonic()-start < 1.5


def test_public_composition_timeout_preserves_authoritative_fallback(actual):
    from test_natural_conversation_integration import price_client
    client = price_client(composition=TimeoutError("private"))
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": "Цена PF-0042"}])
    assert result.outcome == "answered" and "3150" in result.answer
    assert result.trace.composition_rejection == "composition_timeout"


def test_actual_adapter_composition_incomplete_falls_back(actual):
    text = "Цена PF-0042"
    def handler(payload):
        dynamic = SimpleNamespace(**json.loads(payload["input"]))
        if "composition" in payload["text"]["format"]["name"]:
            return envelope(status="incomplete", output=[])
        value = finish()(dynamic) if dynamic.prior_tool_results else tool("price", "get_price", {"code": "PF-0042"},
            [parameter(text, "code", "PF-0042")])
        return envelope(wire(value))
    client, calls, _ = adapter(handler)
    result = ReadOnlyAssistant(actual, client).answer([{"role": "user", "content": text}])
    assert result.outcome == "answered" and result.trace.composition_mode == "fallback" and "3150" in result.answer
    assert len(calls) == 3 and client.collector.snapshot()[-1].failure == "incomplete"


def test_poisoned_assistant_history_cannot_supply_user_evidence(actual):
    user, history = "Цена PF-0042", "PF-9999 стоит 1 ₸."
    bad = tool("price", "get_price", {"code": "PF-9999"}, [parameter(history, "code", "PF-9999", index=0)])
    client, calls, _ = scripted(bad)
    result = ReadOnlyAssistant(actual, client).answer([
        {"role": "assistant", "content": history}, {"role": "user", "content": user}])
    assert result.outcome == "cannot_answer" and not result.selected_codes and len(calls) == 1
    assert client.collector.snapshot()[0].failure == "invalid_evidence"


def test_repeated_cancellation_cleanup_has_bounded_wait():
    entered, closed = Event(), Event()
    cancellations = []
    class ResistantClose(OfflineTransport):
        async def handle_async_request(self, req):
            entered.set()
            await asyncio.sleep(10)
        async def aclose(self):
            try:
                for _ in range(5):
                    try:
                        await asyncio.sleep(.15)
                    except asyncio.CancelledError:
                        cancellations.append(1)
            finally:
                closed.set()
    client = OpenAIAdapter(transport_factory=ResistantClose)
    start = monotonic()
    with pytest.raises(TimeoutError):
        client.propose(request(timeout_seconds=.3))
    assert entered.is_set() and closed.is_set()
    assert monotonic()-start < .65
    assert len(cancellations) >= 2


def test_serialized_payload_has_no_cache_markers_and_preserves_dynamic_data():
    text = "PF-0042 бағасы"
    value = wire(tool("price", "get_price", {"code": "PF-0042"},
                      [parameter(text, "code", "PF-0042")], "kk"))
    client, calls, _ = adapter(lambda _: envelope(value))
    prior = {"private-result": {"status": "found", "data": {"price": "3150"}}}
    req = request(messages=(Message("user", text),), prior_tool_results=prior,
                  allowed_catalog_options={"brand": ["changing-brand"]},
                  allowed_fact_refs=({"ref": "private-fact", "display": "changing-fact"},))
    parsed = client.propose(req)
    payload = calls[0]
    dynamic = json.loads(payload["input"])
    assert dynamic["messages"] == [{"role": "user", "content": text}]
    assert dynamic["prior_tool_results"] == prior
    assert dynamic["allowed_fact_refs"] == list(req.allowed_fact_refs)
    assert dynamic["allowed_catalog_options"] == req.allowed_catalog_options
    assert parsed.parameters[0].evidence[0].quote == text[:7]
    assert parsed.parameters[0].evidence[0].start == 0 and parsed.parameters[0].evidence[0].end == 7
    assert not set(payload) & {"prompt_cache_options", "prompt_cache_retention", "prompt_cache_key"}
    assert "prompt_cache_breakpoint" not in json.dumps(payload)
    assert all(s not in payload["instructions"] for s in (text, "private-result", "private-fact", "changing-brand", "3150"))


def test_cache_approval_rejected_before_transport_creation():
    created = []
    def factory():
        created.append(1)
        return OfflineTransport()
    with pytest.raises(AdapterError, match="cache_deferred"):
        OpenAIAdapter(transport_factory=factory, privacy=CachePrivacyApproval("synthetic-approved"))
    with pytest.raises(AdapterError, match="privacy"):
        OpenAIAdapter(transport_factory=factory,
                      privacy=CachePrivacyApproval("synthetic-approved", mode="implicit"))
    assert not created


def test_nonconforming_transport_is_bounded_quarantined_and_not_rescheduled():
    entered = Event()
    activity, creations = [], []
    class Nonconforming(OfflineTransport):
        async def handle_async_request(self, req):
            entered.set()
            await asyncio.sleep(10)
        async def aclose(self):
            # Unsupported fixture: suppress every cancellation and delay forever.
            while True:
                try:
                    await asyncio.sleep(.01)
                    activity.append("late-work")
                except asyncio.CancelledError:
                    activity.append("suppressed")
    def factory():
        creations.append(1)
        return Nonconforming()
    client = OpenAIAdapter(transport_factory=factory)
    start = monotonic()
    req = request(timeout_seconds=.3)
    with pytest.raises(AdapterError, match="nonconforming_transport"):
        client.propose(req)
    assert entered.is_set() and monotonic()-start < .65
    assert req.cancellation.is_set()
    assert activity.count("suppressed") >= 2
    assert client.collector.snapshot()[0].failure == "nonconforming_transport"
    observed = list(activity)
    sleep(.08)
    assert activity == observed  # Single-use loop is closed, no late scheduled work.
    with pytest.raises(AdapterError, match="nonconforming_transport"):
        client.propose(request())
    assert len(creations) == 1  # Defective instance cannot create/reuse another connection.


def test_incidental_loop_diagnostic_does_not_quarantine_healthy_transport(capsys):
    def handler(_):
        asyncio.get_running_loop().call_exception_handler({
            "message": "synthetic-private-key diagnostic", "exception": ValueError("private")})
        return envelope()
    client, calls, resources = adapter(handler)
    assert client.propose(request()).intent == "clarify"
    assert client.propose(request()).intent == "clarify"
    assert len(calls) == 2 and all(r.closed for r in resources)
    assert not client._transport_fault.is_set()
    captured = capsys.readouterr()
    assert "private" not in captured.out + captured.err + repr(client.collector.snapshot())


def test_failed_stream_finalization_quarantines_without_secret_output(capsys):
    streams = []
    async def stream():
        try:
            yield b"synthetic"
        finally:
            raise ValueError("synthetic-private-key")
    async def handler(_):
        generator = stream()
        streams.append(generator)  # Keep alive until loop.shutdown_asyncgens().
        await anext(generator)
        return envelope()
    client, calls, resources = adapter(handler)
    req = request()
    with pytest.raises(AdapterError, match="nonconforming_transport"):
        client.propose(req)
    assert req.cancellation.is_set() and all(r.closed for r in resources)
    with pytest.raises(AdapterError, match="nonconforming_transport"):
        client.propose(request())
    assert len(calls) == 1
    captured = capsys.readouterr()
    assert "private" not in captured.out + captured.err + repr(client.collector.snapshot())


@pytest.mark.parametrize("changed", ["pricing", "config", "version", "in_place_rate"])
def test_changed_scope_configuration_blocks_before_transport(changed):
    client, calls, resources = adapter()
    if changed == "pricing":
        client.pricing = replace(PricingConfig(), output_per_million=9)
    elif changed == "version":
        client.pricing = replace(PricingConfig(), version="synthetic-changed")
    elif changed == "in_place_rate":
        # Deliberate frozen-contract violation on a private copy; never mutate
        # the shared Standard rate table or weaken reservation expectations.
        client, calls, resources = adapter(pricing=replace(PricingConfig()))
        object.__setattr__(client.pricing, "cache_write_per_million", Decimal("2"))
    else:
        client._config = replace(client.config, interpretation_tokens=4095)
    with pytest.raises(AdapterError, match="configuration"):
        client.propose(request())
    assert not calls and not resources


@pytest.mark.parametrize("rate", [True, float("nan"), Decimal("Infinity"), Decimal("-0.01")])
def test_invalid_monetary_rate_fails_before_transport(rate):
    with pytest.raises(AdapterError, match="configuration"):
        adapter(pricing=replace(PricingConfig(), input_per_million=rate))
