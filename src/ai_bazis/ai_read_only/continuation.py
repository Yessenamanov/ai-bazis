"""Private, bounded one-shot continuation; dialogue text never grants authority."""
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets
from threading import Lock
from time import monotonic

from ai_bazis.product_core.normalize import key, number, profile_value
from ai_bazis.product_core.search import NUMBER_FIELDS
from .contracts import ANSWER_FIELDS, EvidenceSpan, Message
from .tools import IDENTITY_FIELDS

TTL_SECONDS = 600.0
MAX_CONTEXTS = 32


class ContinuationError(ValueError):
    """Reason codes are safe to expose; never include the bearer handle."""
    def __init__(self, reason="invalid_continuation"):
        self.reason = reason
        super().__init__(reason)


class PilotContext:
    """Opaque identity capability, accepted only when registered by this store."""
    __slots__ = ()


@dataclass(frozen=True)
class PendingQuestion:
    question_ref: str
    field: str
    mode: str
    allowed_canonical_values: tuple[str, ...]
    displayed_options: tuple[str, ...] = ()
    offered_canonical_value: str | None = None
    ordinal_allowed: bool = False
    anchor_published: bool = False


@dataclass(frozen=True)
class PendingEvidence:
    field: str
    canonical_value: str | None
    question_ref: str
    origin_request_id: str
    reply_span: EvidenceSpan
    source_version: tuple
    basis: str = "trusted_pending"
    superseded_value: str | None = None


@dataclass(frozen=True)
class UserEvidence:
    field: str
    canonical_value: str
    spans: tuple[EvidenceSpan, ...]
    source_version: tuple
    basis: str = "explicit"


@dataclass(frozen=True)
class ShortReply:
    canonical_value: str | None
    rejected: bool
    start: int
    end: int


@dataclass(frozen=True)
class TrustedPendingQuestion:
    question: PendingQuestion
    validated_constraints: dict
    covered: dict
    unresolved_constraints: dict
    evidence_ledger: tuple[UserEvidence | PendingEvidence, ...]
    snapshot_binding: tuple
    prior_outcome_scope: str
    origin_request_id: str
    pilot_context_id: str
    context_binding: str
    transcript_length: int
    issued_at: str
    expires_at: str
    monotonic_deadline: float
    origin_intent: str = "product"
    origin_answer_fields: tuple[str, ...] = ()
    origin_characteristics: bool = False

    @property
    def field(self):
        return self.question.field


@dataclass(frozen=True)
class Reservation:
    context: PilotContext
    generation: int
    origin_request_id: str
    pilot_context_id: str
    snapshot_binding: tuple
    pending: TrustedPendingQuestion | None = None


@dataclass
class _ContextEntry:
    id: str
    expires: float
    generation: int = 0
    request_id: str | None = None
    handle: str | None = None
    pending: TrustedPendingQuestion | None = None


def snapshot_binding(catalog):
    # Keep the catalog itself as well as id: object reuse cannot resurrect a token.
    versions = tuple(sorted({(p.provenance.source_version, p.provenance.source_sheet,
                              p.provenance.as_of) for p in catalog.records}))
    return (catalog, versions)


def _same_snapshot(left, right):
    return left[0] is right[0] and left[1] == right[1]


def transcript_hash(messages):
    payload = [{"role": m.role, "content": m.content} for m in messages]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def _transcript(messages):
    try:
        result = tuple(Message.parse(m) for m in messages)
    except (ValueError, TypeError):
        raise ContinuationError("invalid_transcript") from None
    if not 1 <= len(result) <= 20 or sum(len(m.content) for m in result) > 20000:
        raise ContinuationError("invalid_transcript")
    return result


class ContinuationStore:
    def __init__(self, *, clock=monotonic):
        self._clock = clock
        self._lock = Lock()
        self._contexts = {}

    def _expire(self, now):
        for context, entry in tuple(self._contexts.items()):
            if entry.expires <= now:
                del self._contexts[context]

    def create_context(self):
        with self._lock:
            now = self._clock()
            self._expire(now)
            if len(self._contexts) >= MAX_CONTEXTS:
                raise ContinuationError("continuation_capacity")
            context = PilotContext()
            self._contexts[context] = _ContextEntry(secrets.token_hex(16), now + TTL_SECONDS)
            return context

    def begin(self, context, handle, transcript, snapshot):
        messages = _transcript(transcript)
        if messages[-1].role != "user":
            raise ContinuationError("invalid_transcript")
        binding = snapshot_binding(snapshot)
        with self._lock:
            now = self._clock()
            self._expire(now)
            if type(context) is not PilotContext or context not in self._contexts:
                raise ContinuationError("invalid_context")
            entry = self._contexts[context]
            pending = None
            if handle is not None:
                pending = entry.pending
                if (type(handle) is not str or not re.fullmatch(r"[0-9a-f]{64}", handle)
                        or pending is None or entry.handle is None
                        or not secrets.compare_digest(handle, entry.handle)):
                    raise ContinuationError("invalid_continuation")
                if pending.monotonic_deadline <= now:
                    raise ContinuationError("expired_continuation")
                if not _same_snapshot(pending.snapshot_binding, binding):
                    raise ContinuationError("source_mismatch")
                if (len(messages) != pending.transcript_length + 1
                        or messages[-1].role != "user"
                        or transcript_hash(messages[:-1]) != pending.context_binding):
                    raise ContinuationError("context_mismatch")
                if pending.prior_outcome_scope not in ("answered", "needs_clarification"):
                    raise ContinuationError("invalid_scope")
            # Consume and reserve before caller interpretation. A fresh request also
            # invalidates old pending. Rejected requests never touch a live entry.
            entry.handle = None
            entry.pending = None
            entry.generation += 1
            entry.request_id = secrets.token_hex(16)
            entry.expires = now + TTL_SECONDS
            return Reservation(context, entry.generation, entry.request_id, entry.id,
                               binding, replace(pending,
                                   validated_constraints=deepcopy(pending.validated_constraints),
                                   covered=deepcopy(pending.covered),
                                   unresolved_constraints=deepcopy(pending.unresolved_constraints))
                               if pending else None)

    def publish(self, reservation, transcript, snapshot, question, validated,
                covered, unresolved, *, ledger=(), prior_outcome_scope="needs_clarification",
                origin_intent="product", origin_answer_fields=(), origin_characteristics=False):
        messages = _transcript(transcript)
        binding = snapshot_binding(snapshot)
        if (messages[-1].role != "assistant" or len(messages) >= 20
                or sum(len(m.content) for m in messages) >= 20000):
            return None
        if (type(question) is not PendingQuestion or not question.anchor_published
                or question.mode not in ("confirm", "choose", "replace")
                or not question.question_ref or question.field not in IDENTITY_FIELDS
                or not 1 <= len(question.allowed_canonical_values) <= 20
                or len(set(question.allowed_canonical_values)) != len(question.allowed_canonical_values)
                or len(question.displayed_options) > 5
                or any(type(v) is not str or not v.strip() or len(v) > 2000
                       for v in question.allowed_canonical_values)
                or len(set(question.displayed_options)) != len(question.displayed_options)
                or not set(question.displayed_options) <= set(question.allowed_canonical_values)
                or question.offered_canonical_value is not None
                and question.offered_canonical_value not in question.allowed_canonical_values
                or question.mode == "confirm" and question.offered_canonical_value is None
                or question.mode in ("choose", "replace") and not question.displayed_options
                or question.ordinal_allowed and not question.displayed_options
                or prior_outcome_scope not in ("answered", "needs_clarification")
                or origin_intent not in ("price", "product", "availability", "search")
                or type(origin_answer_fields) is not tuple or len(origin_answer_fields) > 8
                or any(f not in ANSWER_FIELDS for f in origin_answer_fields)
                or type(origin_characteristics) is not bool
                or len(ledger) > 20):
            return None
        with self._lock:
            now = self._clock()
            self._expire(now)
            entry = self._contexts.get(reservation.context)
            if (entry is None or entry.generation != reservation.generation
                    or entry.request_id != reservation.origin_request_id
                    or not _same_snapshot(reservation.snapshot_binding, binding)):
                return None
            handle = secrets.token_hex(32)
            utc = datetime.now(timezone.utc)
            pending = TrustedPendingQuestion(
                question, deepcopy(validated), deepcopy(covered), deepcopy(unresolved),
                tuple(ledger), binding, prior_outcome_scope, reservation.origin_request_id,
                entry.id, transcript_hash(messages), len(messages), utc.isoformat(),
                datetime.fromtimestamp(utc.timestamp() + TTL_SECONDS, timezone.utc).isoformat(),
                now + TTL_SECONDS, origin_intent, origin_answer_fields, origin_characteristics)
            entry.handle, entry.pending = handle, pending
            entry.expires = pending.monotonic_deadline
            # Do not permit a second publication of the same reservation.
            entry.request_id = None
            return handle


_ORDINALS = {word: index for index, words in enumerate((
    ("первый", "бірінші"), ("второй", "екінші"), ("третий", "үшінші"),
    ("четвёртый", "четвертый", "төртінші"), ("пятый", "бесінші"))) for word in words}
_DECIMAL = re.compile(r"(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)")


def _normalized(field, value):
    if field in NUMBER_FIELDS:
        return number(value)
    if field == "profile":
        return profile_value(value)
    return key(value)


def parse_short_reply(pending, text):
    """Resolve only one whole reply against an already consumed private question."""
    question = pending.question
    start = len(text) - len(text.lstrip())
    end = len(text.rstrip())
    raw = text[start:end].rstrip(".!?。！？")
    end = start + len(raw)
    token = raw.casefold().strip()
    if token in ("да", "иә"):
        if question.mode != "confirm" or question.offered_canonical_value is None:
            raise ContinuationError("short_reply_requires_choice")
        return ShortReply(question.offered_canonical_value, False, start, end)
    if token in ("нет", "жоқ"):
        return ShortReply(None, True, start, end)
    correction = re.fullmatch(r"(?:нет|жоқ)\s*,\s*(.+)", token)
    if correction:
        token = correction.group(1)
    elif token in _ORDINALS:
        index = _ORDINALS[token]
        if not question.ordinal_allowed or index >= len(question.displayed_options):
            raise ContinuationError("invalid_ordinal")
        return ShortReply(question.displayed_options[index], False, start, end)
    if question.field in NUMBER_FIELDS:
        if not _DECIMAL.fullmatch(token) or number(token) <= 0:
            raise ContinuationError("invalid_short_reply")
    elif _DECIMAL.fullmatch(token):
        raise ContinuationError("unbound_short_number")
    try:
        wanted = _normalized(question.field, token)
        matches = [v for v in question.allowed_canonical_values
                   if _normalized(question.field, v) == wanted]
    except ValueError:
        raise ContinuationError("invalid_short_reply") from None
    if len(matches) != 1:
        raise ContinuationError("short_reply_out_of_scope")
    return ShortReply(matches[0], False, start, end)
