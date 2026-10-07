"""Provider-neutral values. Model input is always revalidated at the boundary."""
from dataclasses import asdict, dataclass, field
from threading import Event
from typing import Protocol
from typing import Literal
import json
import re
import unicodedata

ANSWER_PROPERTY_FIELDS = ("brand", "series", "material", "profile", "thickness", "coating", "variants",
                          "length", "working_width", "full_width", "width", "area", "pack_qty")
ANSWER_FIELDS = ("price", "availability", "lead_time") + ANSWER_PROPERTY_FIELDS


class ProposalError(ValueError):
    pass


def strict_object(value, required, optional=()):
    if type(value) is not dict or not set(required) <= value.keys() or value.keys() - set(required) - set(optional):
        raise ProposalError("Invalid object schema")
    return value


def choice(value, allowed):
    if type(value) is not str or value not in allowed:
        raise ProposalError("Invalid enum")
    return value


def strings(value):
    if type(value) is not list or any(type(v) is not str or not v.strip() or len(v) > 2000 for v in value):
        raise ProposalError("Invalid string list")
    return tuple(value)


@dataclass(frozen=True)
class Message:
    role: str
    content: str

    @classmethod
    def parse(cls, value):
        value = asdict(value) if isinstance(value, cls) else value
        strict_object(value, ("role", "content"))
        choice(value["role"], ("user", "assistant"))
        if type(value["content"]) is not str or not value["content"].strip() or len(value["content"]) > 2000:
            raise ProposalError("Invalid message")
        return cls(**value)


@dataclass(frozen=True)
class EvidenceSpan:
    message_index: int
    start: int
    end: int
    quote: str


@dataclass(frozen=True)
class MappingResult:
    canonical_value: str | None
    status: str
    candidates: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParameterEvidence:
    field: str
    raw_value: str | None
    provenance: str
    evidence: tuple[EvidenceSpan, ...]
    mapping: MappingResult

    @classmethod
    def parse(cls, value):
        strict_object(value, ("field", "raw_value", "provenance", "evidence", "mapping"))
        if type(value["field"]) is not str or not value["field"]:
            raise ProposalError("Invalid field")
        for name in ("raw_value",):
            if value[name] is not None and (type(value[name]) is not str or not value[name].strip() or len(value[name]) > 2000):
                raise ProposalError("Invalid raw value")
        choice(value["provenance"], ("explicit", "inferred", "unknown"))
        spans = value["evidence"]
        if type(spans) is not list or len(spans) > 20:
            raise ProposalError("Invalid spans")
        for span in spans:
            strict_object(span, ("message_index", "start", "end", "quote"))
            if any(type(span[k]) is not int or span[k] < 0 for k in ("message_index", "start", "end")) or span["end"] <= span["start"]:
                raise ProposalError("Invalid offset")
            if type(span["quote"]) is not str or not span["quote"] or len(span["quote"]) > 2000:
                raise ProposalError("Invalid quote")
        mapping = value["mapping"]
        strict_object(mapping, ("canonical_value", "status", "candidates"))
        choice(mapping["status"], ("matched", "ambiguous", "unknown"))
        canonical = mapping["canonical_value"]
        if canonical is not None and (type(canonical) is not str or not canonical.strip() or len(canonical) > 2000):
            raise ProposalError("Invalid canonical value")
        candidates = strings(mapping["candidates"])
        if mapping["status"] == "matched" and (canonical is None or candidates != (canonical,)):
            raise ProposalError("Matched mapping must name one value")
        return cls(value["field"], value["raw_value"], value["provenance"],
                   tuple(EvidenceSpan(**s) for s in spans), MappingResult(canonical, mapping["status"], candidates))


@dataclass(frozen=True)
class ModelProposal:
    language: str
    intent: str
    parameters: tuple[ParameterEvidence, ...]
    action: dict
    framing: str = "neutral"
    answer_fields: tuple[str, ...] = ()

    def to_dict(self):
        # JSON array shapes also normalize dataclass instances before validation.
        import json
        return json.loads(json.dumps(asdict(self)))

    @classmethod
    def parse(cls, value):
        if isinstance(value, cls):
            value = value.to_dict()
        strict_object(value, ("language", "intent", "parameters", "action", "framing"), ("answer_fields",))
        choice(value["language"], ("ru", "kk", "mixed", "unknown"))
        choice(value["intent"], ("search", "product", "price", "availability", "clarify", "unsupported"))
        choice(value["framing"], ("neutral", "greeting"))
        requested = value.get("answer_fields", [])
        if type(requested) is not list or len(requested) > 8:
            raise ProposalError("Invalid answer fields")
        for name in requested:
            choice(name, ANSWER_FIELDS)
        if len(set(requested)) != len(requested):
            raise ProposalError("Duplicate answer field")
        if type(value["parameters"]) is not list or len(value["parameters"]) > 20:
            raise ProposalError("Invalid parameters")
        parameters = tuple(ParameterEvidence.parse(p) for p in value["parameters"])
        if len({p.field for p in parameters}) != len(parameters):
            raise ProposalError("Duplicate parameter")
        action = value["action"]
        if type(action) is not dict:
            raise ProposalError("Invalid action")
        kind = choice(action.get("kind"), ("tool", "clarify", "finish"))
        if kind == "tool":
            strict_object(action, ("kind", "name", "arguments"))
            choice(action["name"], ("search_products", "get_product", "get_price", "get_availability", "get_catalog_options"))
            if type(action["arguments"]) is not dict:
                raise ProposalError("Invalid arguments")
        elif kind == "finish":
            strict_object(action, ("kind", "tool_result_id", "view"))
            choice(action["view"], ("product", "price", "availability"))
            if type(action["tool_result_id"]) is not str or not action["tool_result_id"] or len(action["tool_result_id"]) > 100:
                raise ProposalError("Invalid result reference")
        else:
            strict_object(action, ("kind", "fields", "reason"))
            strings(action["fields"])
            choice(action["reason"], ("missing", "ambiguous", "inferred", "conflicting", "unknown_mapping"))
        return cls(value["language"], value["intent"], parameters, dict(action), value["framing"], tuple(requested))


@dataclass(frozen=True)
class ToolResult:
    status: str
    data: dict | None = None
    candidates: tuple[dict, ...] = ()
    clarify_fields: tuple[str, ...] = ()
    total_candidates: int = 0
    truncated: bool = False
    error: dict | None = None

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class ModelRequest:
    policy: str
    messages: tuple[Message, ...]
    tool_schemas: tuple[dict, ...]
    prior_tool_results: dict
    allowed_catalog_options: dict
    remaining_steps: int
    timeout_seconds: float = 20.0
    cancellation: Event = field(default_factory=Event, repr=False, compare=False)
    stage: str = "interpretation"
    allowed_fact_refs: tuple[dict, ...] = ()
    allowed_questions: tuple[dict, ...] = ()
    terminal_outcome: str | None = None


class ModelClient(Protocol):
    def propose(self, request: ModelRequest) -> "ModelProposal | ConversationResponsePlan":
        """Honor timeout_seconds/cancellation; never retry automatically."""
        ...


@dataclass
class TurnTrace:
    messages: tuple[dict, ...] = ()
    calls: list[dict] = field(default_factory=list)
    parameters: list[dict] = field(default_factory=list)
    language: str = "ru"
    outcome: str | None = None
    elapsed_seconds: float = 0.0
    model_metadata: dict | None = None
    composition_mode: str = "fallback"
    composition_rejection: str | None = None
    consumed_refs: list[dict] = field(default_factory=list)
    composition_seconds: float = 0.0
    composition_steps: int = 0
    continuation: dict = field(default_factory=dict)
    clarification_context: dict | None = None


@dataclass(frozen=True)
class AnswerResult:
    outcome: str
    language: str
    answer: str
    selected_codes: tuple[str, ...] = ()
    facts: tuple[dict, ...] = ()
    clarification: dict | None = None
    error: dict | None = None
    provenance: tuple[dict, ...] = ()
    trace: TurnTrace = field(default_factory=TurnTrace)
    continuation_handle: str | None = None

    def to_dict(self):
        return asdict(self)


Act = Literal["greeting", "acknowledgement", "transition", "clarification_reason",
              "continue_selection", "neutral_close", "store_redirect"]
ACTS = ("greeting", "acknowledgement", "transition", "clarification_reason",
        "continue_selection", "neutral_close", "store_redirect")


def plain_text(value):
    if type(value) is not str or not value.strip():
        raise ProposalError("invalid_plain_text")
    if any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in value):
        raise ProposalError("invalid_plain_text")
    if re.search(r"[<>`*_{}\[\]\\#|~]|(?:https?://|www\.|\w+://|[A-Za-z]:/)|"
                 r"(?<!\w)/(?:[a-z0-9._~-]+/)+[a-z0-9._~-]+|"
                 r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|ru|kz|io|dev)\b", value, re.I):
        raise ProposalError("invalid_plain_text")
    return value


@dataclass(frozen=True)
class Part:
    type: str
    text: str | None = None
    ref: str | None = None

    def to_dict(self):
        return {"type": self.type, "text" if self.type == "text" else "ref":
                self.text if self.type == "text" else self.ref}


@dataclass(frozen=True)
class Move:
    type: str
    act: Act | None = None
    text: str | None = None
    ref: str | None = None
    question_ref: str | None = None
    parts: tuple[Part, ...] = ()

    def to_dict(self):
        if self.type == "conversation":
            return {"type": self.type, "act": self.act, "text": self.text}
        if self.type == "fact":
            return {"type": self.type, "ref": self.ref}
        return {"type": self.type, "question_ref": self.question_ref,
                "parts": [p.to_dict() for p in self.parts]}


@dataclass(frozen=True)
class ConversationResponsePlan:
    version: str
    language: str
    moves: tuple[Move, ...]

    def to_dict(self):
        return {"version": self.version, "language": self.language,
                "moves": [m.to_dict() for m in self.moves]}

    @classmethod
    def parse(cls, value):
        if isinstance(value, cls):
            value = value.to_dict()
        strict_object(value, ("version", "language", "moves"))
        choice(value["version"], ("1",))
        choice(value["language"], ("ru", "kk"))
        if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > 8192:
            raise ProposalError("plan_size")
        if type(value["moves"]) is not list or not 1 <= len(value["moves"]) <= 8:
            raise ProposalError("move_count")
        moves, prose, questions = [], [], 0
        for move in value["moves"]:
            if type(move) is not dict:
                raise ProposalError("move_schema")
            kind = choice(move.get("type"), ("conversation", "fact", "clarification"))
            if kind == "conversation":
                strict_object(move, ("type", "act", "text"))
                choice(move["act"], ACTS)
                prose.append(plain_text(move["text"]))
                moves.append(Move(kind, act=move["act"], text=move["text"]))
            elif kind == "fact":
                strict_object(move, ("type", "ref"))
                plain_text(move["ref"])
                moves.append(Move(kind, ref=move["ref"]))
            else:
                strict_object(move, ("type", "question_ref", "parts"))
                plain_text(move["question_ref"])
                questions += 1
                if type(move["parts"]) is not list or not 1 <= len(move["parts"]) <= 5:
                    raise ProposalError("parts_count")
                parts = []
                for part in move["parts"]:
                    if type(part) is not dict:
                        raise ProposalError("part_schema")
                    pk = choice(part.get("type"), ("text", "options"))
                    field_name = "text" if pk == "text" else "ref"
                    strict_object(part, ("type", field_name))
                    plain_text(part[field_name])
                    if pk == "text":
                        prose.append(part["text"])
                    parts.append(Part(pk, **{field_name: part[field_name]}))
                moves.append(Move(kind, question_ref=move["question_ref"], parts=tuple(parts)))
        if questions > 2 or sum(map(len, prose)) > 600:
            raise ProposalError("prose_bounds")
        return cls(value["version"], value["language"], tuple(moves))
