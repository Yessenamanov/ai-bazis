"""Exact catalog filtering and a small catalog-token parser."""
from dataclasses import dataclass
import re

from .errors import CoreError
from .models import CatalogOptions, Product, SearchResult
from .normalize import clean, key, number, phrase_in, profile_value

TEXT_FIELDS = ("code", "category", "name", "subcategory", "brand", "series", "material", "profile", "availability", "unit")
NUMBER_FIELDS = ("thickness", "length", "width", "working_width", "full_width", "area", "pack_qty")
OPTION_FIELDS = ("category", "brand", "series", "profile", "thickness", "color", "coating", "name", "material", "availability", "unit")


def _values(product, field):
    if field == "color":
        return product.variants
    if field == "coating":
        return product.coating
    value = getattr(product, field)
    return () if value is None else (str(value),)


def _matches(product, field, value):
    if field in NUMBER_FIELDS:
        return getattr(product, field) == value
    if field == "profile":
        return profile_value(product.profile) == profile_value(value)
    if field == "color":
        # Exact catalog phrase/token, including explicit color words within RAL labels.
        return any(phrase_in(value, candidate) for candidate in product.variants)
    return any(key(candidate) == key(value) for candidate in _values(product, field))


@dataclass(frozen=True)
class Catalog:
    records: tuple[Product, ...]

    def _filters(self, filters):
        result = {}
        for field, raw in filters.items():
            if field not in TEXT_FIELDS + NUMBER_FIELDS + ("color", "coating"):
                raise CoreError("invalid_query", f"Unknown filter: {field}")
            if raw is None or isinstance(raw, (dict, list, tuple, bool)) or not clean(raw):
                raise CoreError("invalid_query", f"Invalid value for {field}")
            if field in NUMBER_FIELDS:
                try:
                    value = number(raw)
                    if value <= 0:
                        raise ValueError()
                except ValueError as exc:
                    raise CoreError("invalid_query", f"Invalid numeric filter: {field}") from exc
            elif field == "profile":
                value = profile_value(raw)
                if value is None:
                    raise CoreError("invalid_query", "Invalid profile")
            else:
                value = clean(raw)
            result[field] = value
        return result

    def _parse(self, query):
        if not isinstance(query, str) or not clean(query):
            raise CoreError("invalid_query", "Query must be nonempty text")
        raw = key(query)
        codes = [p.code for p in self.records if key(p.code) == raw]
        if codes:
            return {"code": codes[0]}
        # A standalone SKU (including a nonexistent one) remains an exact-code request.
        if re.fullmatch(r"[a-z]+-\d+", raw):
            return {"code": query}
        remaining = raw
        filters = {}
        for field in ("category", "brand", "series", "profile", "coating", "color"):
            eligible = (p for p in self.records if p.record_type != "reference"
                        and all(_matches(p, known, value) for known, value in filters.items()))
            catalog_values = {v for p in eligible for v in _values(p, field)}
            if field == "series":
                # Profile identifiers are consumed by the profile boundary below.
                # Arbitrary series still require their exact catalog spelling.
                catalog_values = {v for v in catalog_values if profile_value(v) is None}
            if field == "profile":
                profiles = {profile_value(v) for v in catalog_values}
                catalog_values = {token for token in re.findall(r"(?<!\w)[^\W_]+(?!\w)", remaining)
                                  if profile_value(token) is not None and profile_value(token) in profiles}
            if field == "color":
                catalog_values |= {token for value in catalog_values for token in re.findall(r"[^\W\d_]+", key(value))
                                   if len(token) > 2 and token != "ral"}
                catalog_values |= {token for value in catalog_values for token in re.findall(r"\bral \d{4}\b", key(value))}
            hits = sorted((value for value in catalog_values if phrase_in(value, remaining)), key=lambda v: (-len(key(v)), key(v)))
            if hits:
                chosen = hits[0]
                filters[field] = chosen
                remaining = re.sub(r"(?<!\w)" + re.escape(key(chosen)) + r"(?!\w)", " ", remaining)
                # Nested values have been consumed; independent competing values are invalid.
                if any(phrase_in(value, remaining) for value in catalog_values):
                    raise CoreError("invalid_query", f"Multiple values for {field}; use structured filters")
        decimals = re.findall(r"(?<!\w)\d+[.,]\d+(?!\w)", remaining)
        if len(decimals) == 1:
            filters["thickness"] = decimals[0]
            remaining = remaining.replace(decimals[0], " ")
        elif len(decimals) > 1:
            raise CoreError("invalid_query", "Multiple numeric values; use structured filters")
        if clean(remaining) or not filters:
            # No fuzzy/semantic interpretation: unsupported words yield a successful no-match.
            return {"name": clean(query)}
        return filters

    def search(self, query: str | None = None, **filters) -> SearchResult:
        if query is not None:
            parsed = self._parse(query)
            for field, value in parsed.items():
                normalize = profile_value if field == "profile" else key
                if field in filters and normalize(filters[field]) != normalize(value):
                    raise CoreError("invalid_query", f"Conflicting query and filter: {field}")
                filters[field] = value
        if not filters:
            raise CoreError("invalid_query", "Provide a query or structured filters")
        normalized = self._filters(filters)
        # Exact identity wins over less-specific descriptions; references still excluded.
        if "code" in normalized:
            normalized = {"code": normalized["code"]}
        candidates = tuple(sorted((p for p in self.records if p.record_type != "reference"
                                   and all(_matches(p, field, value) for field, value in normalized.items())), key=lambda p: p.code))
        status = "found" if len(candidates) == 1 else "needs_clarification" if candidates else "not_found"
        clarify = tuple(field for field in OPTION_FIELDS if len({tuple(_values(p, field)) for p in candidates}) > 1) if len(candidates) > 1 else ()
        return SearchResult(status, candidates, clarify)

    def get_price(self, code: str) -> SearchResult:
        return self.search(code=code)

    def get_catalog_options(self, **filters) -> CatalogOptions:
        if filters:
            result = self.search(**filters)
        else:
            candidates = tuple(sorted((p for p in self.records if p.record_type != "reference"), key=lambda p: p.code))
            status = "found" if len(candidates) == 1 else "needs_clarification" if candidates else "not_found"
            clarify = tuple(field for field in OPTION_FIELDS if len({tuple(_values(p, field)) for p in candidates}) > 1)
            result = SearchResult(status, candidates, clarify)
        values = {field: tuple(sorted({value for p in result.candidates for value in _values(p, field)}, key=key))
                  for field in OPTION_FIELDS}
        return CatalogOptions(values, result)
