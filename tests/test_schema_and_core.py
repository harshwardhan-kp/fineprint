"""Offline tests for schema round-trip, lead_time forecasting, and extract verification rules."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from fineprint.docs import Document, Page
from fineprint.extract import _verify_clause
from fineprint.lead_time import forecast_lead_time
from fineprint.llm import call_structured
from fineprint.schema import (
    CLAUSE_TYPES,
    CRITICAL_CLAUSE_TYPES,
    BidExposure,
    BidTerms,
    Clarification,
    Clause,
    ClauseExposure,
    Input,
    LeadTimeForecast,
    LevelResult,
    PackageReview,
    Ranking,
    SourceRef,
)


def test_schema_round_trip() -> None:
    assert len(CLAUSE_TYPES) == 13
    assert "base_price" in CRITICAL_CLAUSE_TYPES
    assert "escalation" in CRITICAL_CLAUSE_TYPES

    src = SourceRef(
        doc_id="q1.pdf",
        page=2,
        line=14,
        quote="Total Lump Sum: $1,000,000",
        match="exact",
        match_score=1.0,
    )
    cl = Clause(
        clause_id="bid1:base_price",
        bid_id="bid1",
        type="base_price",
        status="present",
        params={"total": 1_000_000.0, "currency": "USD"},
        sources=[src],
        confidence=0.95,
        needs_human=False,
        critical=True,
        note="Lump sum price",
    )
    bt = BidTerms(
        bid_id="bid1",
        vendor="Alpha Electric",
        doc_id="q1.pdf",
        clauses=[cl],
        model="gpt-5.4-mini",
        cost_usd=0.002,
        latency_s=1.2,
        cached=True,
    )
    lt = LeadTimeForecast(
        equipment_class="switchgear",
        quoted_weeks=[40, 44],
        p10_weeks=44.0,
        p50_weeks=50.0,
        p90_weeks=58.0,
        ship_date_p10=date(2027, 10, 24),
        ship_date_p50=date(2027, 12, 5),
        ship_date_p90=date(2028, 1, 30),
        method="split_conformal_ratio",
        coverage_heldout=0.82,
        n_history=50,
        drivers=["Historical median slip 1.19x"],
        sources=["lead_time_history.csv"],
    )
    ce = ClauseExposure(
        clause_id="bid1:escalation",
        type="escalation",
        usd_p10=0.0,
        usd_p50=15000.0,
        usd_p90=80000.0,
        formula="base * share * change",
        inputs=[Input(name="base_price", value=1_000_000.0, origin="document", source=src)],
    )
    be = BidExposure(
        bid_id="bid1",
        base_price=1_000_000.0,
        items=[ce],
        total_p10=0.0,
        total_p50=15000.0,
        total_p90=80000.0,
        adjusted_p10=1_000_000.0,
        adjusted_p50=1_015_000.0,
        adjusted_p90=1_080_000.0,
        lead_time=lt,
        unpriced_risks=[],
    )
    lvl = LevelResult(
        package_id="PKG-1",
        ranking=[
            Ranking(
                bid_id="bid1",
                rank=1,
                base_price=1_000_000.0,
                adjusted_p10=1_000_000.0,
                adjusted_p50=1_015_000.0,
                adjusted_p90=1_080_000.0,
            )
        ],
        recommendation="award",
        recommended_bid="bid1",
        reasons=["Single verified bid"],
        paper_lowest_bid="bid1",
        flipped=False,
        clarifications=[
            Clarification(
                bid_id="bid1",
                clause_type="escalation",
                question="Please cap escalation.",
                why="Uncapped escalation.",
                source=src,
            )
        ],
        needs_human=[],
    )
    rev = PackageReview(
        package_id="PKG-1",
        context={"package_id": "PKG-1"},
        bids=[bt],
        exposures=[be],
        level=lvl,
        run={"model": "gpt-5.4-mini", "cost_usd": 0.002, "latency_s": 1.2},
    )

    dumped = rev.model_dump_json()
    restored = PackageReview.model_validate_json(dumped)
    assert restored == rev


def test_lead_time_fallback_when_csv_missing(tmp_path: Path) -> None:
    lt = forecast_lead_time(
        equipment_class="switchgear",
        quoted_weeks=[40, 44],
        award_date="2026-12-20",
        history_csv=tmp_path / "does_not_exist.csv",
        basis="after_approved_drawings",
    )
    assert lt.method == "class_prior_fallback"
    assert lt.n_history == 0
    assert lt.coverage_heldout is None
    assert lt.p10_weeks < lt.p50_weeks < lt.p90_weeks
    assert any("FALLBACK PRIOR" in d for d in lt.drivers)
    assert any("after approved drawings" in d for d in lt.drivers)


def test_lead_time_split_conformal_with_history(tmp_path: Path) -> None:
    csv_path = tmp_path / "hist.csv"
    lines = ["order_id,equipment_class,vendor_tier,quoted_weeks,actual_weeks,order_date"]
    for i in range(20):
        q = 40
        a = 44 + (i % 6) * 2
        lines.append(f"ORD-{i},switchgear,tier1,{q},{a},2024-{(i % 12) + 1:02d}-10")
    csv_path.write_text("\n".join(lines), encoding="utf-8")

    lt = forecast_lead_time(
        equipment_class="switchgear",
        quoted_weeks=[40, 40],
        award_date="2026-12-20",
        history_csv=csv_path,
    )
    assert lt.method == "split_conformal_ratio"
    assert lt.n_history == 20
    assert lt.coverage_heldout is not None
    assert 0.0 <= lt.coverage_heldout <= 1.0
    assert lt.p10_weeks <= lt.p50_weeks <= lt.p90_weeks


def test_extract_verify_drops_hallucinated_quotes_and_numbers() -> None:
    doc = Document(
        doc_id="q.txt",
        path="/fake/q.txt",
        pages=(
            Page(
                number=1,
                text="Price Validity: Quote valid for 30 days.\nLiquidated damages: 0.5% per week.",
                lines=("Price Validity: Quote valid for 30 days.", "Liquidated damages: 0.5% per week."),
            ),
        ),
    )

    # Hallucinated quote -> present downgraded to ambiguous with needs_human
    c1 = _verify_clause(
        "bid1",
        "escalation",
        {"status": "present", "index": "copper", "quotes": ["This sentence is not in the doc."], "note": ""},
        doc,
    )
    assert c1.status == "ambiguous"
    assert c1.needs_human is True
    assert len(c1.dropped_claims) >= 1

    # Unverified number (60 not in "30 days") -> dropped + confidence penalty
    c2 = _verify_clause(
        "bid1",
        "price_validity",
        {"status": "present", "days": 60, "quotes": ["Price Validity: Quote valid for 30 days."], "note": ""},
        doc,
    )
    assert "days" not in c2.params
    assert c2.confidence == pytest.approx(0.80)
    assert any("days=60" in d for d in c2.dropped_claims)

    # Silent audit catches "Liquidated damages" keyword -> confidence 0.55 + needs_human
    c3 = _verify_clause(
        "bid1",
        "liquidated_damages",
        {"status": "silent", "quotes": [], "note": ""},
        doc,
    )
    assert c3.status == "silent"
    assert c3.confidence == pytest.approx(0.55)
    assert c3.needs_human is True


def test_llm_offline_cache_miss_raises(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="LLM cache miss"):
        call_structured(
            system_prompt="test",
            user_text="never cached text",
            schema_name="test_schema",
            json_schema={"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            offline=True,
            cache_path=tmp_path / "empty_cache.jsonl",
        )
