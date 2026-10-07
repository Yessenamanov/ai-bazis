"""Provider-neutral values. Model input is always revalidated at the boundary."""
from dataclasses import asdict, dataclass, field
from threading import Event
from typing import Protocol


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

    def to_dict(self):
        # JSON array shapes also normalize dataclass instances before validation.
        import json
        return json.loads(json.dumps(asdict(self)))

    @classmethod
    def parse(cls, value):
        if isinstance(value, cls):
            value = value.to_dict()
        strict_object(value, ("language", "intent", "parameters", "action", "framing"))
        choice(value["language"], ("ru", "kk", "mixed", "unknown"))
        choice(value["intent"], ("search", "product", "price", "availability", "clarify", "unsupported"))
        choice(value["framing"], ("neutral", "greeting"))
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
        return cls(value["language"], value["intent"], parameters, dict(action), value["framing"])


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


class ModelClient(Protocol):
    def propose(self, request: ModelRequest) -> ModelProposal:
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

    def to_dict(self):
        return asdict(self)
