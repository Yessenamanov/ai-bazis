"""One synthetic interpretation, inert by default. No customer data or stages C/D.

The durable exclusive ledger is also the single-use admission lock. Never delete
or rotate it to retry. A partial/crashed claim remains spent/unknown. This controls
this entry point, not arbitrary Python, other keys or the absolute remote invoice.
"""
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
from time import monotonic

import httpx2

from .contracts import Message, ModelRequest
from .openai_adapter import (
    AdapterConfig, AdapterError, CachePrivacyApproval, OpenAIAdapter,
    PricingConfig, RuntimeAuth, _checkpoint, _json, _label,
)

RESERVATION = Decimal("0.08096")
ALLOWANCE = Decimal("0.10")
INPUT_CAP = 16000
VISIBLE_BYTES = 13952
OUTPUT_CAP = 4096
# Smoke approval is independent of adapter defaults and the shared pricing
# instance. Updating either cannot redefine these reviewed admission values.
PRICING_VERSION = "openai-standard-usd-2026-10-09"
_APPROVED_PRICING_VALUES = (
    "gpt-6.1-sol", Decimal("2"), Decimal("0.10"), Decimal("2.50"), Decimal("10"),
)
# One path for every invocation from this checkout, independent of cwd/options.
LEDGER = Path(__file__).resolve().parents[3] / ".tmp" / "single_smoke" / "admission.json"


def _approved_pricing():
    # Fresh value object, all fields explicit: no second mutable rate authority
    # and no duplicate accounting formula. The reviewed tuple is immutable.
    return PricingConfig(PRICING_VERSION, *_APPROVED_PRICING_VALUES)


def today():
    return datetime.now(timezone.utc).date().isoformat()


@dataclass(frozen=True)
class SmokeApproval:
    reference: str
    business_auth: bool = False
    privacy: bool = False
    budget: bool = False
    input_overhead: bool = False
    pricing_reviewed_on: str = ""

    def validate(self):
        if (not _label(self.reference) or any(v is not True for v in
                (self.business_auth, self.privacy, self.budget, self.input_overhead))):
            raise AdapterError("approval_required")
        # Versioned assumptions must be reverified on the operation's UTC day.
        if self.pricing_reviewed_on != today():
            raise AdapterError("stale_pricing")


class SingleSmokeGuard:
    def __init__(self, ledger, approval, allowance=ALLOWANCE):
        self.ledger = Path(ledger)
        self.approval = approval
        self.allowance = allowance
        self._claimed = False
        self._state = None
        self.cost = None

    def wrap(self, transport, config, pricing, model_request, deadline):
        guard = self
        # Default transport construction has no I/O; reservation is at send.
        base = transport if transport is not None else httpx2.AsyncHTTPTransport(retries=0)

        class GuardedTransport(httpx2.AsyncBaseTransport):
            async def handle_async_request(self, request):
                _checkpoint(model_request, deadline)
                guard.reserve(request, config, pricing, model_request.stage)
                _checkpoint(model_request, deadline)
                return await base.handle_async_request(request)

            async def aclose(self):
                await base.aclose()

        return GuardedTransport()

    def reserve(self, request, config, pricing, stage):
        self.approval.validate()
        if (type(self.allowance) is not Decimal or not self.allowance.is_finite()
                or not RESERVATION <= self.allowance <= ALLOWANCE):
            raise AdapterError("budget")
        if config != AdapterConfig() or stage != "interpretation":
            raise AdapterError("smoke_configuration")
        if pricing != _approved_pricing():
            raise AdapterError("stale_pricing")
        if (request.method != "POST" or str(request.url) != "https://api.openai.com/v1/responses"
                or len(request.content) > VISIBLE_BYTES):
            raise AdapterError("input_bound")
        payload = _json(request.content)
        expected_keys = {"model", "reasoning", "instructions", "input", "store", "background",
                         "service_tier", "max_output_tokens", "text", "prompt_cache_options"}
        if (set(payload) != expected_keys or payload["model"] != "gpt-6.1-sol"
                or payload["reasoning"] != {"effort": "medium"}
                or payload["store"] is not False or payload["background"] is not False
                or payload["service_tier"] != "default"
                or type(payload["max_output_tokens"]) is not int
                or payload["max_output_tokens"] != OUTPUT_CAP
                or payload["prompt_cache_options"] != {"mode": "explicit"}
                or payload["text"]["format"]["strict"] is not True
                or payload["text"]["format"]["name"] != "bazis_interpretation_v1"):
            raise AdapterError("smoke_configuration")
        if self._claimed:
            raise AdapterError("single_send_exhausted")
        self._state = {"version": 1, "attempts": 1, "reserved_usd": str(RESERVATION),
                       "actual_usd": None, "status": "attempted_usage_unknown",
                       "pricing_version": PRICING_VERSION, "reviewed_on": today(),
                       "input_cap": INPUT_CAP, "output_cap": OUTPUT_CAP}
        try:
            self.ledger.parent.mkdir(parents=True, exist_ok=True)
            # O_EXCL is cross-process admission. Persist/fsync BEFORE delegation.
            with self.ledger.open("x", encoding="utf-8") as handle:
                self._claimed = True
                handle.write(json.dumps(self._state, sort_keys=True))
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError:
            raise AdapterError("single_send_exhausted") from None
        except OSError:
            raise AdapterError("ledger_io") from None

    def reconcile(self, envelope):
        if not self._claimed or type(envelope) is not dict:
            raise AdapterError("usage_unknown")
        if envelope.get("model") != "gpt-6.1-sol":
            raise AdapterError("model_mismatch")
        if envelope.get("service_tier") != "default":
            raise AdapterError("tier_mismatch")
        usage = envelope.get("usage")
        try:
            if (type(usage) is not dict or set(usage) != {"input_tokens", "output_tokens", "total_tokens",
                    "input_tokens_details", "output_tokens_details"}
                    or type(usage["input_tokens_details"]) is not dict
                    or set(usage["input_tokens_details"]) != {"cached_tokens", "cache_write_tokens"}
                    or type(usage["output_tokens_details"]) is not dict
                    or set(usage["output_tokens_details"]) != {"reasoning_tokens"}):
                raise AdapterError("usage_unknown")
            i, o, t = (usage[k] for k in ("input_tokens", "output_tokens", "total_tokens"))
            details = usage["input_tokens_details"]
            c, w = details["cached_tokens"], details["cache_write_tokens"]
            r = usage["output_tokens_details"]["reasoning_tokens"]
        except (TypeError, KeyError):
            raise AdapterError("usage_unknown") from None
        if (any(type(v) is not int or v < 0 for v in (i, o, t, c, w, r))
                or t != i + o or c + w > i or r > o):
            raise AdapterError("usage_unknown")
        if c or w:
            raise AdapterError("unexpected_cache")
        if i > INPUT_CAP or o > OUTPUT_CAP:
            raise AdapterError("usage_bound")
        if envelope.get("status") not in ("completed", "incomplete", "failed", "cancelled"):
            raise AdapterError("usage_unknown")
        cost = _approved_pricing().cost_usd(i, 0, 0, o)
        state = {**self._state, "reserved_usd": "0", "actual_usd": str(cost),
                 "status": "terminal_usage_known", "input_tokens": i, "output_tokens": o}
        pending = self.ledger.with_suffix(".pending")
        try:
            with pending.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(state, sort_keys=True))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(pending, self.ledger)
        except OSError:
            raise AdapterError("ledger_io") from None
        self._state, self.cost = state, cost


def synthetic_request():
    return ModelRequest("Synthetic smoke only. Interpret the user's request; no facts or prices.",
                        (Message("user", "Помогите выбрать профлист"),), (), {}, {}, 1)


def run_smoke(*, live=False, approval=None, auth=None, ledger=LEDGER,
              transport_factory=None, offline=False):
    """Offline is a test seam: never accepts credentials and still requires approvals."""
    if live is not True:
        raise AdapterError("live_mode_required")
    if type(approval) is not SmokeApproval:
        raise AdapterError("approval_required")
    approval.validate()
    guard = SingleSmokeGuard(ledger, approval)
    client = OpenAIAdapter(offline=offline, auth=auth, transport_factory=transport_factory,
        privacy=CachePrivacyApproval(approval.reference, no_breakpoints=True), admission=guard)
    started = monotonic()
    failure = None
    try:
        client.propose(synthetic_request())
    except TimeoutError:
        failure = "timeout"
    except AdapterError as exc:
        failure = exc.category
    metrics = client.collector.snapshot()[-1]
    return {"status": failure or "completed", "elapsed_seconds": round(monotonic()-started, 6),
            "model": metrics.returned_model, "tier": metrics.service_tier,
            "input_tokens": metrics.input_tokens, "output_tokens": metrics.output_tokens,
            "total_tokens": metrics.total_tokens,
            "reasoning_tokens": metrics.reasoning_output_tokens,
            "cached_tokens": metrics.cached_input_tokens, "cache_write_tokens": metrics.cache_write_tokens,
            "estimated_cost_usd": str(guard.cost) if guard.cost is not None else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    for flag in ("business-auth-approved", "privacy-approved", "budget-approved", "input-overhead-approved"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--approval-reference", default="")
    parser.add_argument("--pricing-reviewed-on", default="")
    parser.add_argument("--project", default="")
    parser.add_argument("--organization", default="")
    args = parser.parse_args(argv)
    try:
        if not args.live:
            raise AdapterError("live_mode_required")
        approval = SmokeApproval(args.approval_reference, args.business_auth_approved,
            args.privacy_approved, args.budget_approved, args.input_overhead_approved, args.pricing_reviewed_on)
        approval.validate()  # Do not access the injected key before authorization.
        auth = RuntimeAuth(os.environ.get("AI_BAZIS_SMOKE_API_KEY", ""), args.project, args.organization)
        result = run_smoke(live=True, approval=approval, auth=auth)
    except AdapterError as exc:
        result = {"status": exc.category}
    except Exception:
        result = {"status": "operator_error"}  # Never print raw I/O/auth errors.
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
