"""Actual SDK/mock HTTP only; network forbidden, no credentials or paid requests."""
import asyncio
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from decimal import Decimal
import json
import multiprocessing
from pathlib import Path

import httpx2
import pytest

from ai_bazis.ai_read_only.openai_adapter import (
    AdapterConfig, AdapterError, CachePrivacyApproval, OpenAIAdapter, PricingConfig, RuntimeAuth,
    SOL_STANDARD_PRICING,
)
from ai_bazis.ai_read_only.single_smoke import (
    ALLOWANCE, RESERVATION, SingleSmokeGuard, SmokeApproval, main, run_smoke, synthetic_request, today,
)
from test_openai_adapter_integration import MockHTTP, deny_network, envelope


def approved(**changes):
    return replace(SmokeApproval("synthetic-owner-approval", True, True, True, True, today()), **changes)


def response(**changes):
    result = envelope()
    result["usage"]["input_tokens_details"] = {"cached_tokens": 0, "cache_write_tokens": 0}
    result.update(changes)
    return result


def setup(ledger, handler=lambda _: response(), approval=None, allowance=ALLOWANCE, config=AdapterConfig(),
          pricing=PricingConfig()):
    calls, resources = [], []
    guard = SingleSmokeGuard(ledger, approved() if approval is None else approval, allowance)
    client = OpenAIAdapter(config, admission=guard, pricing=pricing,
        privacy=CachePrivacyApproval("synthetic-approved", no_breakpoints=True),
        transport_factory=lambda: MockHTTP(handler, calls, resources))
    return client, guard, calls, resources


def state(ledger):
    return json.loads(ledger.read_text())


@pytest.fixture
def mutate_shared_pricing():
    """Deliberate frozen-instance violation, restored even after a RED assertion."""
    original = vars(SOL_STANDARD_PRICING).copy()
    def mutate(**changes):
        for field, value in changes.items():
            object.__setattr__(SOL_STANDARD_PRICING, field, value)
    try:
        yield mutate
    finally:
        for field, value in original.items():
            object.__setattr__(SOL_STANDARD_PRICING, field, value)


@pytest.mark.parametrize("field,value", [
    ("input_per_million", Decimal("1")),
    ("cache_read_per_million", Decimal("0.01")),
    ("cache_write_per_million", Decimal("1")),
    ("output_per_million", Decimal("1")),
    ("version", "synthetic-unapproved"),
    ("model", "synthetic-unapproved"),
])
def test_s1_shared_pricing_drift_rejected_without_spending_ledger(
        tmp_path, mutate_shared_pricing, field, value):
    mutate_shared_pricing(**{field: value})
    ledger = tmp_path / "admission.json"
    client, guard, calls, _ = setup(ledger, pricing=SOL_STANDARD_PRICING)
    with pytest.raises(AdapterError, match="stale_pricing"):
        client.propose(synthetic_request())
    assert calls == [] and not ledger.exists() and not guard._claimed
    assert guard._state is None and guard.cost is None
    # The same guard still has its one send after rejected drift.
    client = OpenAIAdapter(pricing=PricingConfig(), admission=guard,
        privacy=CachePrivacyApproval("synthetic-approved", no_breakpoints=True),
        transport_factory=lambda: MockHTTP(lambda _: response(), calls, []))
    assert client.propose(synthetic_request()).intent == "clarify"
    assert len(calls) == 1 and state(ledger)["attempts"] == 1


@pytest.mark.parametrize("source", ["new_config", "changed_defaults"])
def test_s1_unapproved_configuration_independent_of_shared_defaults(
        tmp_path, monkeypatch, mutate_shared_pricing, source):
    # Matching mutable defaults/global must not redefine the reviewed rates.
    mutate_shared_pricing(output_per_million=Decimal("1"))
    if source == "changed_defaults":
        defaults = PricingConfig.__init__.__defaults__
        monkeypatch.setattr(PricingConfig.__init__, "__defaults__", (*defaults[:-1], Decimal("1")))
        pricing = PricingConfig()
    else:
        pricing = PricingConfig(output_per_million=Decimal("1"))
    ledger = tmp_path / "admission.json"
    client, guard, calls, _ = setup(ledger, pricing=pricing)
    with pytest.raises(AdapterError, match="stale_pricing"):
        client.propose(synthetic_request())
    assert calls == [] and not ledger.exists() and not guard._claimed


def test_s1_reconcile_approved_decimal_rates_after_shared_mutation(tmp_path, mutate_shared_pricing):
    ledger = tmp_path / "admission.json"
    client, guard, calls, _ = setup(ledger)
    assert client.propose(synthetic_request()).intent == "clarify"
    mutate_shared_pricing(input_per_million=Decimal("2"), output_per_million=Decimal("1"))
    result = response()
    result["usage"].update(input_tokens=1000, output_tokens=1000, total_tokens=2000)
    guard.reconcile(result)
    assert type(guard.cost) is Decimal
    assert guard.cost == Decimal("0.012"), guard.cost
    assert Decimal(state(ledger)["actual_usd"]) == Decimal("0.012")
    assert len(calls) == 1


def test_exact_serialized_privacy_reservation_and_restart(tmp_path):
    ledger = tmp_path / "admission.json"
    def handler(payload):
        assert state(ledger)["reserved_usd"] == "0.08096"
        assert state(ledger)["attempts"] == 1 and state(ledger)["actual_usd"] is None
        assert payload["prompt_cache_options"] == {"mode": "explicit"}
        assert payload["store"] is False and payload["background"] is False
        assert payload["model"] == "gpt-6.1-sol" and payload["service_tier"] == "default"
        assert payload["reasoning"] == {"effort": "medium"} and payload["max_output_tokens"] == 4096
        assert payload["text"]["format"]["strict"] is True
        assert not set(payload) & {"tools", "previous_response_id", "conversation", "prompt_cache_retention"}
        assert "prompt_cache_breakpoint" not in json.dumps(payload)
        return response()
    client, guard, calls, resources = setup(ledger, handler)
    assert client.propose(synthetic_request()).intent == "clarify"
    assert guard.cost == Decimal("0.0005") and state(ledger)["reserved_usd"] == "0"
    assert type(client.collector.snapshot()[0].estimated_cost_usd) is Decimal
    assert client.collector.snapshot()[0].estimated_cost_usd == guard.cost
    with pytest.raises(AdapterError, match="single_send_exhausted"):
        client.propose(synthetic_request())
    restarted, _, other_calls, _ = setup(ledger)
    with pytest.raises(AdapterError, match="single_send_exhausted"):
        restarted.propose(synthetic_request())
    assert len(calls) == 1 and other_calls == [] and all(r.closed for r in resources)


@pytest.mark.parametrize("field", ["business_auth", "privacy", "budget", "input_overhead"])
def test_missing_owner_authorization_blocks_before_http(tmp_path, field):
    client, _, calls, _ = setup(tmp_path / "admission.json", approval=approved(**{field: False}))
    with pytest.raises(AdapterError, match="approval_required"):
        client.propose(synthetic_request())
    assert not calls and not (tmp_path / "admission.json").exists()


def test_operator_inert_no_key_access_no_secret_output(monkeypatch, capsys):
    import os
    original = os.environ.get
    def denied(key, *args):
        if key == "AI_BAZIS_SMOKE_API_KEY":
            raise AssertionError("Credentials must not be accessed before approvals")
        return original(key, *args)
    monkeypatch.setattr("ai_bazis.ai_read_only.single_smoke.os.environ.get", denied)
    assert main([]) == 1
    assert main(["--live"]) == 1
    output = capsys.readouterr().out
    assert "live_mode_required" in output and "approval_required" in output
    assert "Traceback" not in output
    with pytest.raises(AdapterError, match="live_mode_required"):
        run_smoke(approval=approved())


@pytest.mark.parametrize("mode,ttl,no_breakpoints", [("implicit", "30m", True), ("explicit", "24h", True),
                                                        ("explicit", "30m", False), ("explicit", "30m", 1)])
def test_unapproved_cache_configuration_no_transport(mode, ttl, no_breakpoints):
    created = []
    with pytest.raises(AdapterError):
        OpenAIAdapter(privacy=CachePrivacyApproval("synthetic", mode, ttl, no_breakpoints),
                      transport_factory=lambda: created.append(1))
    assert not created


def test_live_adapter_no_admission_guard_is_blocked():
    with pytest.raises(AdapterError, match="admission_required"):
        OpenAIAdapter(offline=False, auth=RuntimeAuth("synthetic", "synthetic", "synthetic"),
                      privacy=CachePrivacyApproval("synthetic", no_breakpoints=True))


def test_expired_deadline_during_reservation_does_not_send(tmp_path, monkeypatch):
    import time
    client, guard, calls, _ = setup(tmp_path / "ledger.json")
    original = guard.reserve
    def delayed(*args):
        original(*args)
        time.sleep(0.15)
    monkeypatch.setattr(guard, "reserve", delayed)
    with pytest.raises(TimeoutError):
        client.propose(replace(synthetic_request(), timeout_seconds=0.1))
    assert not calls and state(guard.ledger)["reserved_usd"] == str(RESERVATION)


@pytest.mark.parametrize("change", ["model", "tier", "cached", "written", "usage_missing", "write_missing",
                                   "bool_counter", "total", "input_cap", "output_cap", "reasoning", "usage_extra"])
def test_provider_contract_violation_retains_reservation_and_blocks_restart(tmp_path, change):
    result = response()
    u = result["usage"]
    if change == "model": result["model"] = "unexpected-model"
    elif change == "tier": result["service_tier"] = "priority"
    elif change == "cached": u["input_tokens_details"]["cached_tokens"] = 1
    elif change == "written": u["input_tokens_details"]["cache_write_tokens"] = 1
    elif change == "usage_missing": result.pop("usage")
    elif change == "write_missing": u["input_tokens_details"].pop("cache_write_tokens")
    elif change == "bool_counter": u["input_tokens"] = True
    elif change == "total": u["total_tokens"] = 131
    elif change == "input_cap": u.update(input_tokens=16001, total_tokens=16031)
    elif change == "output_cap": u.update(output_tokens=4097, total_tokens=4197)
    elif change == "reasoning": u["output_tokens_details"]["reasoning_tokens"] = 31
    elif change == "usage_extra": u["unexpected_billable_tokens"] = 1
    ledger = tmp_path / "admission.json"
    client, guard, calls, _ = setup(ledger, lambda _: result)
    with pytest.raises(AdapterError): client.propose(synthetic_request())
    assert len(calls) == 1 and guard.cost is None
    assert state(ledger)["reserved_usd"] == str(RESERVATION)
    restarted, _, sends, _ = setup(ledger)
    with pytest.raises(AdapterError, match="single_send_exhausted"): restarted.propose(synthetic_request())
    assert not sends


@pytest.mark.parametrize("failure", ["transport", "timeout", "incomplete", "failed", "http500", "output"])
def test_failed_attempts_zero_retries_no_secret_leak(tmp_path, failure, capsys):
    ledger = tmp_path / "admission.json"
    calls, resources = [], []
    async def handler(payload):
        if failure == "transport": raise httpx2.ConnectError("synthetic-private-key")
        if failure == "timeout": await asyncio.sleep(1)
        if failure == "http500": return httpx2.Response(500, json={"error": {"message": "synthetic-private-key"}})
        if failure == "output": return response(output=[{"type": "function_call", "secret": "synthetic-private-key"}])
        return response(status=failure)
    client, guard, calls, resources = setup(ledger, handler)
    req = replace(synthetic_request(), timeout_seconds=0.1 if failure == "timeout" else 20)
    with pytest.raises((AdapterError, TimeoutError)) as exc: client.propose(req)
    assert len(calls) == 1 and state(ledger)["attempts"] == 1
    assert "synthetic-private-key" not in str(exc.value) + repr(client.collector.snapshot()) + ledger.read_text()
    assert not capsys.readouterr().out
    if failure in ("incomplete", "failed", "output"):
        assert guard.cost == Decimal("0.0005")
    else:
        assert guard.cost is None and state(ledger)["reserved_usd"] == str(RESERVATION)
    restarted, _, sends, _ = setup(ledger)
    with pytest.raises(AdapterError, match="single_send_exhausted"): restarted.propose(synthetic_request())
    assert not sends and all(r.closed for r in resources)


@pytest.mark.parametrize("change", ["budget", "nan_budget", "float_budget", "increased_budget", "price", "review",
                                    "config", "stage", "input", "crashed_ledger"])
def test_invalid_admission_prevents_transmission(tmp_path, change):
    ledger = tmp_path / "admission.json"
    kwargs = {}
    req = synthetic_request()
    if change == "budget": kwargs["allowance"] = Decimal("0.08")
    elif change == "nan_budget": kwargs["allowance"] = Decimal("NaN")
    elif change == "float_budget": kwargs["allowance"] = 0.1
    elif change == "increased_budget": kwargs["allowance"] = Decimal("1")
    elif change == "price": kwargs["pricing"] = replace(PricingConfig(), output_per_million=9)
    elif change == "review": kwargs["approval"] = approved(pricing_reviewed_on="2026-01-01")
    elif change == "config": kwargs["config"] = replace(AdapterConfig(), interpretation_tokens=4095)
    elif change == "stage": req = replace(req, stage="composition")
    elif change == "input": req = replace(req, policy="x" * 14000)
    elif change == "crashed_ledger": ledger.write_text("{")
    client, _, calls, _ = setup(ledger, **kwargs)
    with pytest.raises(AdapterError):
        client.compose(req) if change == "stage" else client.propose(req)
    assert not calls


def test_actual_operator_mock_result_is_sanitized(tmp_path):
    calls, resources = [], []
    result = run_smoke(live=True, approval=approved(), offline=True, ledger=tmp_path / "ledger.json",
        transport_factory=lambda: MockHTTP(lambda _: response(), calls, resources))
    assert result["status"] == "completed" and result["estimated_cost_usd"] == "0.0005"
    assert result["input_tokens"] == 100 and len(calls) == 1
    assert not set(result) & {"answer", "messages", "api_key", "output", "config"}


def process_operator(args):
    # Explicit network denial also applies inside spawned Windows processes.
    ledger, send_log, ready, start = map(Path, args)
    mp = pytest.MonkeyPatch()
    deny_network.__wrapped__(mp)
    ready.write_text("ready")
    import time
    deadline = time.monotonic() + 15
    while not start.exists():
        if time.monotonic() > deadline: raise RuntimeError("test synchronization timeout")
        time.sleep(0.01)
    calls, resources = [], []
    def handler(payload):
        with send_log.open("a") as handle: handle.write("send\n")
        return response()
    return run_smoke(live=True, approval=approved(), offline=True, ledger=ledger,
        transport_factory=lambda: MockHTTP(handler, calls, resources))["status"]


def test_two_concurrent_operator_processes_only_one_transmission(tmp_path):
    import time
    start = tmp_path / "start"
    ledger, sends = tmp_path / "ledger.json", tmp_path / "sends"
    ready = [tmp_path / "ready0", tmp_path / "ready1"]
    with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
        tasks = [pool.submit(process_operator, tuple(map(str, (ledger, sends, r, start)))) for r in ready]
        deadline = time.monotonic() + 20
        while not all(r.exists() for r in ready):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        start.write_text("go")
        outcomes = [task.result(timeout=20) for task in tasks]
    assert sorted(outcomes) == ["completed", "single_send_exhausted"]
    assert sends.read_text() == "send\n" and state(ledger)["attempts"] == 1
