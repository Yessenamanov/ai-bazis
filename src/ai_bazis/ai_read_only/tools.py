"""Strict, bounded JSON facade over the existing read-only Product Core."""
from dataclasses import asdict

from ai_bazis.product_core.errors import CoreError
from ai_bazis.product_core.normalize import clean, number
from ai_bazis.product_core.search import NUMBER_FIELDS, OPTION_FIELDS

from .contracts import ProposalError, ToolResult

IDENTITY_FIELDS = (
    "category", "name", "subcategory", "brand", "series", "material", "profile",
    "thickness", "color", "coating", "length", "width", "working_width",
    "full_width", "area", "pack_qty",
)
TOOL_NAMES = ("search_products", "get_product", "get_price", "get_availability", "get_catalog_options")
_CANDIDATE_FIELDS = (
    "code", "category", "name", "brand", "series", "profile", "thickness",
    "variants", "coating", "record_type", "warnings", "source_version", "source_row",
)
_PROVENANCE_FIELDS = ("source_version", "source_sheet", "source_row", "imported_at", "as_of")
_ERROR_MESSAGES = {
    "invalid_query": "Invalid read-tool arguments.",
    "source_unavailable": "Catalog source is unavailable.",
    "partial_data": "Catalog source validation failed.",
    "permission_denied": "Read access was denied.",
    "tool_error": "Read-tool execution failed.",
}


def tool_schemas() -> tuple[dict, ...]:
    """Provider-neutral JSON schemas; adapters may translate their envelope."""
    text = {"type": "string", "minLength": 1}
    filters = {"type": "object", "additionalProperties": False,
               "properties": {field: dict(text) for field in IDENTITY_FIELDS}}
    search = {"type": "object", "additionalProperties": False,
              "properties": {"code": text, "filters": {**filters, "minProperties": 1},
                             "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
              "oneOf": [{"required": ["code"], "not": {"required": ["filters"]}},
                        {"required": ["filters"], "not": {"required": ["code"]}}]}
    detail = {"type": "object", "additionalProperties": False,
              "properties": {"code": text}, "required": ["code"]}
    options = {"type": "object", "additionalProperties": False,
               "properties": {"filters": filters,
                              "fields": {"type": "array", "minItems": 1, "uniqueItems": True,
                                         "items": {"type": "string", "enum": list(OPTION_FIELDS)}},
                              "limit": {"type": "integer", "minimum": 1, "maximum": 20}}}
    return tuple({"name": name, "parameters": search if name == "search_products" else
                  options if name == "get_catalog_options" else detail} for name in TOOL_NAMES)


def _text(value):
    if not isinstance(value, str) or not clean(value):
        raise ValueError("Expected nonempty text")
    return value


def _filters(value, *, required=False):
    if not isinstance(value, dict) or (required and not value):
        raise ValueError("Expected identity filters")
    if set(value) - set(IDENTITY_FIELDS):
        raise ValueError("Unknown identity filter")
    for field, raw in value.items():
        _text(raw)
        if field in NUMBER_FIELDS and number(raw) <= 0:
            raise ValueError("Expected positive decimal")
    return dict(value)


def _limit(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError("Invalid result limit")
    return value


def _product(product):
    result = product.to_dict()
    result.pop("source_file", None)
    # Product.to_dict keeps tuple containers; JSON projection uses arrays.
    for field in ("variants", "coating", "warnings"):
        result[field] = list(result[field])
    return result


def _error(code, issues=()):
    safe_issues = []
    for issue in issues:
        raw = asdict(issue)
        safe_issues.append({"source_row": raw.get("source_row"),
                            "field": raw.get("field") if raw.get("field") in IDENTITY_FIELDS +
                            ("code", "price", "unit", "availability", "schema", "record_type") else "source",
                            "reason": "Source validation failed.", "related_row": raw.get("related_row")})
    return ToolResult("error", error={"code": code,
                      "safe_message": _ERROR_MESSAGES.get(code, _ERROR_MESSAGES["tool_error"]),
                      "issues": safe_issues})


class ReadOnlyTools:
    def __init__(self, catalog):
        self.catalog = catalog
        self._option_results = {}

    def validate(self, name, arguments) -> tuple[dict, int, tuple[str, ...]]:
        """Validate an action without touching Core or interpreting user evidence."""
        try:
            if name not in TOOL_NAMES or not isinstance(arguments, dict):
                raise ValueError("Unknown tool or arguments")
            args = dict(arguments)
            fields = ()
            if name == "search_products":
                if set(args) - {"code", "filters", "limit"} or ("code" in args) == ("filters" in args):
                    raise ValueError("Exclusive code/filter mode required")
                limit = _limit(args.get("limit", 10), 10)
                filters = {"code": _text(args["code"])} if "code" in args else _filters(args["filters"], required=True)
            elif name == "get_catalog_options":
                if set(args) - {"filters", "fields", "limit"}:
                    raise ValueError("Unknown options argument")
                filters = _filters(args.get("filters", {}))
                limit = _limit(args.get("limit", 20), 20)
                fields = args.get("fields", ["brand", "series", "profile", "thickness", "color", "coating"]
                                  if filters else ["category"])
                if not isinstance(fields, list) or not fields or any(not isinstance(f, str) or f not in OPTION_FIELDS for f in fields) or len(fields) != len(set(fields)):
                    raise ValueError("Invalid option fields")
            else:
                if set(args) != {"code"}:
                    raise ValueError("Only code permitted")
                filters = {"code": _text(args["code"])}
                limit = 10
            return filters, limit, tuple(fields)
        except (ValueError, TypeError) as exc:
            raise ProposalError("Invalid read-tool arguments") from exc

    def execute(self, name, arguments) -> ToolResult:
        """Reject malformed arguments before dispatch; never reinterpret failures."""
        try:
            filters, limit, fields = self.validate(name, arguments)
        except ProposalError:
            return _error("invalid_query")
        try:
            if name == "get_catalog_options":
                options = self.catalog.get_catalog_options(**filters)
                self._option_results[tuple(sorted(filters.items()))] = options
                result = options.result
                values = {field: list(options.values[field][:limit]) for field in fields}
                totals = {field: len(options.values[field]) for field in fields}
                return ToolResult(result.status, data={"values": values, "total_values": totals},
                                  clarify_fields=result.clarify_fields, total_candidates=len(result.candidates),
                                  truncated=any(count > limit for count in totals.values()))
            result = self.catalog.get_price(filters["code"]) if name == "get_price" else self.catalog.search(**filters)
            total = len(result.candidates)
            candidates = tuple({field: item[field] for field in _CANDIDATE_FIELDS}
                               for product in result.candidates[:limit] for item in [_product(product)])
            data = None if result.status == "not_found" else {}
            if result.status == "found" and total == 1 and name != "search_products":
                product = _product(result.candidates[0])
                if name == "get_product":
                    data = {"product": product}
                else:
                    fields = ("price", "unit") if name == "get_price" else ("availability", "lead_time")
                    data = {field: product[field] for field in ("code", "record_type", "warnings") + fields}
                    data["provenance"] = {field: product[field] for field in _PROVENANCE_FIELDS}
                    if name == "get_price":
                        data["currency"] = "KZT"
            # Preserve ambiguity even if a malformed/custom Core reports found.
            status = "needs_clarification" if total > 1 else result.status
            return ToolResult(status, data=data, candidates=candidates,
                              clarify_fields=result.clarify_fields, total_candidates=total, truncated=total > limit)
        except CoreError as exc:
            return _error(exc.code, exc.issues)
        except Exception:
            return _error("tool_error")
