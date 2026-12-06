"""Shared Pydantic v2 data models and clause taxonomy for Fine Print."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

# Ordered clause taxonomy (base_price + 12 commercial clauses = 13 total)
CLAUSE_TYPES: tuple[str, ...] = (
    "base_price",
    "price_validity",
    "escalation",
    "tariff_passthrough",
    "payment_terms",
    "liquidated_damages",
    "warranty",
    "delivery_terms",
    "storage",
    "cancellation",
    "change_order_rates",
    "lead_time",
    "startup_commissioning",
)

CRITICAL_CLAUSE_TYPES: frozenset[str] = frozenset(
    {
        "base_price",
        "price_validity",
        "escalation",
        "liquidated_damages",
        "lead_time",
    }
)

CLAUSE_LABELS: dict[str, str] = {
    "base_price": "Base Price",
    "price_validity": "Price Validity",
    "escalation": "Price Escalation",
    "tariff_passthrough": "Tariff Passthrough",
    "payment_terms": "Payment Terms",
    "liquidated_damages": "Liquidated Damages",
    "warranty": "Warranty",
    "delivery_terms": "Delivery / Freight",
    "storage": "Storage Fees",
    "cancellation": "Cancellation",
    "change_order_rates": "Change Order Rates",
    "lead_time": "Lead Time",
    "startup_commissioning": "Startup & Commissioning",
}


class SourceRef(BaseModel):
    doc_id: str
    page: int
    line: int | None
    quote: str
    match: Literal["exact", "normalized", "fuzzy"]
    match_score: float = Field(ge=0.0, le=1.0)


class Clause(BaseModel):
    clause_id: str  # f"{bid_id}:{type}"
    bid_id: str
    type: str
    status: Literal["present", "silent", "ambiguous"]
    params: dict[str, Any] = Field(default_factory=dict)
    sources: list[SourceRef] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    needs_human: bool
    critical: bool
    note: str = ""
    dropped_claims: list[str] = Field(default_factory=list)


class BidTerms(BaseModel):
    bid_id: str
    vendor: str | None
    doc_id: str
    clauses: list[Clause]
    model: str
    cost_usd: float
    latency_s: float
    cached: bool


class LeadTimeForecast(BaseModel):
    equipment_class: str
    quoted_weeks: list[int] | None
    p10_weeks: float
    p50_weeks: float
    p90_weeks: float
    ship_date_p10: date
    ship_date_p50: date
    ship_date_p90: date
    method: str
    coverage_heldout: float | None
    n_history: int
    drivers: list[str]
    sources: list[str]


class Input(BaseModel):
    name: str
    value: Any
    origin: Literal["document", "assumption", "forecast"]
    source: SourceRef | None = None


class ClauseExposure(BaseModel):
    clause_id: str
    type: str
    usd_p10: float
    usd_p50: float
    usd_p90: float
    formula: str
    inputs: list[Input] = Field(default_factory=list)
    unpriced: bool = False
    note: str = ""


class BidExposure(BaseModel):
    bid_id: str
    base_price: float | None
    items: list[ClauseExposure] = Field(default_factory=list)
    total_p10: float
    total_p50: float
    total_p90: float
    adjusted_p10: float
    adjusted_p50: float
    adjusted_p90: float
    lead_time: LeadTimeForecast | None
    unpriced_risks: list[str] = Field(default_factory=list)


class Clarification(BaseModel):
    bid_id: str
    clause_type: str
    question: str
    why: str
    source: SourceRef | None = None


class Ranking(BaseModel):
    bid_id: str
    rank: int
    base_price: float | None
    adjusted_p10: float
    adjusted_p50: float
    adjusted_p90: float


class LevelResult(BaseModel):
    package_id: str
    ranking: list[Ranking]
    recommendation: Literal["award", "hold"]
    recommended_bid: str | None
    reasons: list[str]
    paper_lowest_bid: str | None
    flipped: bool
    clarifications: list[Clarification]
    needs_human: list[str]


class PackageReview(BaseModel):
    package_id: str
    context: dict[str, Any]
    bids: list[BidTerms]
    exposures: list[BidExposure]
    level: LevelResult
    run: dict[str, Any]
