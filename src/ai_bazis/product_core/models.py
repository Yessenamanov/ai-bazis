from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Literal


@dataclass(frozen=True)
class Provenance:
    source_file: str
    source_version: str
    source_sheet: str
    source_row: int
    imported_at: str
    as_of: str = "unknown"


@dataclass(frozen=True)
class Product:
    code: str
    category: str
    name: str
    subcategory: str | None
    brand: str | None
    series: str | None
    material: str | None
    thickness: Decimal | str | None
    length: Decimal | None
    width: Decimal | None
    working_width: Decimal | None
    full_width: Decimal | None
    area: Decimal | None
    variants: tuple[str, ...]
    coating: tuple[str, ...]
    price: Decimal | None
    unit: str
    availability: str
    lead_time: str | None
    pack_qty: Decimal | None
    note: str | None
    profile: str | None
    record_type: Literal["product", "reference", "calculated_bundle"]
    provenance: Provenance
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        """Decimal values serialize as strings; provenance is explicit per candidate."""
        result = asdict(self)
        result.update(result.pop("provenance"))
        for field, value in result.items():
            if isinstance(value, Decimal):
                result[field] = str(value)
        return result


@dataclass(frozen=True)
class SearchResult:
    status: Literal["found", "needs_clarification", "not_found"]
    candidates: tuple[Product, ...]
    clarify_fields: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {"status": self.status, "candidates": [p.to_dict() for p in self.candidates],
                "clarify_fields": list(self.clarify_fields)}


@dataclass(frozen=True)
class CatalogOptions:
    values: dict[str, tuple[str, ...]]
    result: SearchResult

    def to_dict(self) -> dict:
        return {"values": self.values, **self.result.to_dict()}
