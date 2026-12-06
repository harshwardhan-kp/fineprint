"""Offline tests for exposure.py, level.py, report.py, and server path restrictions."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from fineprint.exposure import price_exposure
from fineprint.level import level_commercial
from fineprint.report import render_report
from fineprint.schema import (
    CLAUSE_TYPES,
    CRITICAL_CLAUSE_TYPES,
    BidTerms,
    Clause,
    LeadTimeForecast,
    PackageReview,
    SourceRef,
)
from fineprint.server import _resolve_allowed_path


def _base_context() -> dict[str, Any]:
    return {
        "package_id": "TEST-SWGR",
        "project": "Test Data Center",
        "equipment_class": "switchgear",
        "currency": "USD",
        "quote_date": "2026-11-20",
        "expected_award_date": "2026-12-20",
        "award_date_latest": "2027-01-31",
        "need_on_site_date": "2027-11-15",
        "energization_date": "2028-02-01",
        "delay_cost_per_week": 85000,
        "assumptions": {
            "commodity_share": {"copper": 0.22, "steel": 0.12},
            "commodity_annual_vol": {"copper": 0.24, "steel": 0.18},
            "commodity_annual_drift": {"copper": 0.04, "steel": 0.02},
            "requote_uplift_pct": [0.02, 0.06],
            "freight_pct_if_excluded": [0.015, 0.035],
            "cost_of_capital_annual": 0.09,
            "warranty_value_pct_per_year": 0.015,
            "cancel_probability": 0.03,
            "tariff_change_probability": 0.25,
            "tariff_change_pct": [0.05, 0.15],
            "imported_share": 0.4,
            "site_not_ready_probability": 0.3,
            "site_not_ready_months": [1, 4],
            "change_order_hours_expected": [120, 400],
        },
    }


def _make_bid(
    bid_id: str,
    vendor: str,
    overrides: dict[str, tuple[str, dict[str, Any]]],
) -> BidTerms:
    src = SourceRef(
        doc_id=f"{bid_id}.pdf",
        page=1,
        line=1,
        quote="Verified clause excerpt",
        match="exact",
        match_score=1.0,
    )
    clauses: list[Clause] = []
    for ctype in CLAUSE_TYPES:
        status, params = overrides.get(ctype, ("silent", {}))
        critical = ctype in CRITICAL_CLAUSE_TYPES
        conf = 0.95 if status == "present" else (0.50 if status == "ambiguous" else 0.80)
        needs_human = (conf < 0.70) or (critical and status != "present")
        clauses.append(
            Clause(
                clause_id=f"{bid_id}:{ctype}",
                bid_id=bid_id,
                type=ctype,
                status=status,  # type: ignore[arg-type]
                params=params,
                sources=([src] if status != "silent" else []),
                confidence=conf,
                needs_human=needs_human,
                critical=critical,
            )
        )
    return BidTerms(
        bid_id=bid_id,
        vendor=vendor,
        doc_id=f"{bid_id}.pdf",
        clauses=clauses,
        model="test-model",
        cost_usd=0.0,
        latency_s=0.0,
        cached=True,
    )


def _sample_lt(p10: float = 44.0, p50: float = 52.0, p90: float = 60.0) -> LeadTimeForecast:
    return LeadTimeForecast(
        equipment_class="switchgear",
        quoted_weeks=[40, 44],
        p10_weeks=p10,
        p50_weeks=p50,
        p90_weeks=p90,
        ship_date_p10=date(2027, 10, 24),
        ship_date_p50=date(2027, 12, 19),
        ship_date_p90=date(2028, 2, 13),
        method="split_conformal_ratio",
        coverage_heldout=0.80,
        n_history=40,
        drivers=["Test driver"],
        sources=["test.csv"],
    )


def test_exposure_is_deterministic() -> None:
    ctx = _base_context()
    bid = _make_bid(
        "bid_c",
        "Vendor C",
        {
            "base_price": ("present", {"total": 1_500_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 30}),
            "escalation": ("present", {"index": "COMEX copper", "share_pct": 22.0, "cap_pct": None, "until": "shipment"}),
            "liquidated_damages": ("present", {"excluded": True}),
            "lead_time": ("present", {"weeks_min": 40, "weeks_max": 44, "basis": "ARO"}),
            "delivery_terms": ("present", {"incoterm_or_fob": "FOB Origin", "freight_included": False}),
            "tariff_passthrough": ("present", {"applies": True}),
            "storage": ("present", {"free_days": 30, "fee_per_month": 5000.0}),
            "payment_terms": ("present", {"deposit_pct": 20.0, "net_days": 30}),
            "cancellation": ("present", {"fee_pct": 25.0}),
            "warranty": ("present", {"months": 12, "starts": "shipment"}),
            "startup_commissioning": ("present", {"included": False, "rate_per_day": 2500.0}),
        },
    )
    lt = _sample_lt()
    e1 = price_exposure(bid, ctx, lt)
    e2 = price_exposure(bid, ctx, lt)
    assert e1 == e2
    assert e1.total_p10 <= e1.total_p50 <= e1.total_p90
    assert e1.adjusted_p50 == pytest.approx(1_500_000.0 + e1.total_p50)


def test_uncapped_escalation_exceeds_capped() -> None:
    ctx = _base_context()
    lt = _sample_lt(46.0, 52.0, 60.0)
    common = {
        "base_price": ("present", {"total": 2_000_000.0, "currency": "USD"}),
        "price_validity": ("present", {"days": 90}),
        "liquidated_damages": ("present", {"rate_per_week_pct": 0.5, "cap_pct": 10.0, "excluded": False}),
        "lead_time": ("present", {"weeks_min": 40, "weeks_max": 44, "basis": "ARO"}),
    }
    uncapped_bid = _make_bid(
        "uncapped",
        "Uncapped Co",
        {**common, "escalation": ("present", {"index": "COMEX copper", "share_pct": 25.0, "cap_pct": None, "until": "shipment"})},
    )
    capped_bid = _make_bid(
        "capped",
        "Capped Co",
        {**common, "escalation": ("present", {"index": "COMEX copper", "share_pct": 25.0, "cap_pct": 3.0, "until": "shipment"})},
    )
    firm_bid = _make_bid(
        "firm",
        "Firm Co",
        {**common, "escalation": ("present", {"index": "none"})},
    )

    e_unc = price_exposure(uncapped_bid, ctx, lt)
    e_cap = price_exposure(capped_bid, ctx, lt)
    e_firm = price_exposure(firm_bid, ctx, lt)

    esc_unc = next(i for i in e_unc.items if i.type == "escalation")
    esc_cap = next(i for i in e_cap.items if i.type == "escalation")
    esc_firm = next(i for i in e_firm.items if i.type == "escalation")

    assert esc_firm.usd_p90 == 0.0
    assert esc_unc.usd_p90 > esc_cap.usd_p90 > 0.0
    assert esc_cap.usd_p90 <= 2_000_000.0 * 0.03 + 0.01


def test_silent_critical_clause_is_unpriced_zero() -> None:
    ctx = _base_context()
    bid = _make_bid(
        "silent_bid",
        "Silent Co",
        {
            "base_price": ("present", {"total": 1_000_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 90}),
            "escalation": ("present", {"index": "none"}),
            "lead_time": ("present", {"weeks_min": 36, "weeks_max": 40, "basis": "ARO"}),
            # liquidated_damages intentionally silent
        },
    )
    exp = price_exposure(bid, ctx, _sample_lt())
    ld_item = next(i for i in exp.items if i.type == "liquidated_damages")
    assert ld_item.unpriced is True
    assert ld_item.usd_p10 == 0.0
    assert ld_item.usd_p50 == 0.0
    assert ld_item.usd_p90 == 0.0
    assert any("liquidated_damages" in r for r in exp.unpriced_risks)


def test_level_award_and_flip_logic() -> None:
    ctx = _base_context()
    lt_fast = _sample_lt(36.0, 40.0, 44.0)
    lt_slow = _sample_lt(48.0, 56.0, 66.0)

    # Clean bid B: slightly higher base price, firm terms -> clear award
    bid_b = _make_bid(
        "bid_b",
        "Clean Vendor B",
        {
            "base_price": ("present", {"total": 1_530_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 90}),
            "escalation": ("present", {"index": "none"}),
            "liquidated_damages": ("present", {"rate_per_week_pct": 0.5, "cap_pct": 10.0, "excluded": False}),
            "lead_time": ("present", {"weeks_min": 36, "weeks_max": 40, "basis": "ARO"}),
            "delivery_terms": ("present", {"incoterm_or_fob": "DDP Jobsite", "freight_included": True}),
        },
    )
    # Risky bid C: lowest paper base price, uncapped copper escalation + 30d validity + LDs excluded + FOB origin
    bid_c = _make_bid(
        "bid_c",
        "Risky Vendor C",
        {
            "base_price": ("present", {"total": 1_490_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 30}),
            "escalation": ("present", {"index": "COMEX copper", "share_pct": 28.0, "cap_pct": None, "until": "shipment"}),
            "liquidated_damages": ("present", {"excluded": True}),
            "lead_time": ("present", {"weeks_min": 44, "weeks_max": 50, "basis": "after_approved_drawings"}),
            "delivery_terms": ("present", {"incoterm_or_fob": "FOB Factory", "freight_included": False}),
        },
    )

    exp_b = price_exposure(bid_b, ctx, lt_fast)
    exp_c = price_exposure(bid_c, ctx, lt_slow)
    lvl = level_commercial([exp_b, exp_c], [bid_b, bid_c], ctx)

    assert lvl.paper_lowest_bid == "bid_c"
    assert lvl.ranking[0].bid_id == "bid_b"
    assert lvl.flipped is True
    assert lvl.recommendation == "award"
    assert lvl.recommended_bid == "bid_b"
    assert any(c.bid_id == "bid_c" and c.clause_type == "escalation" for c in lvl.clarifications)
    assert any(c.bid_id == "bid_c" and c.clause_type == "liquidated_damages" for c in lvl.clarifications)

    # Render HTML report smoke check
    review = PackageReview(
        package_id=ctx["package_id"],
        context=ctx,
        bids=[bid_b, bid_c],
        exposures=[exp_b, exp_c],
        level=lvl,
        run={"model": "test-model", "cost_usd": 0.004, "latency_s": 1.5, "bids_total": 2, "bids_cached": 2},
    )
    html_out = render_report(review)
    assert "<!DOCTYPE html>" in html_out
    assert "RECOMMEND AWARD" in html_out
    assert "RANKING FLIPPED" in html_out
    assert "Clean Vendor B" in html_out
    assert "http://" not in html_out and "https://" not in html_out  # no external assets


def test_level_hold_on_range_overlap_and_critical_needs_human() -> None:
    ctx = _base_context()
    lt = _sample_lt(40.0, 44.0, 50.0)

    # Top bid has silent LD (critical needs_human) -> must HOLD
    bid_1 = _make_bid(
        "bid_1",
        "Silent Top",
        {
            "base_price": ("present", {"total": 1_000_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 90}),
            "escalation": ("present", {"index": "none"}),
            "lead_time": ("present", {"weeks_min": 36, "weeks_max": 40, "basis": "ARO"}),
        },
    )
    bid_2 = _make_bid(
        "bid_2",
        "Close Second",
        {
            "base_price": ("present", {"total": 1_010_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 90}),
            "escalation": ("present", {"index": "copper", "share_pct": 20.0, "cap_pct": 5.0, "until": "shipment"}),
            "liquidated_damages": ("present", {"rate_per_week_pct": 0.5, "cap_pct": 10.0, "excluded": False}),
            "lead_time": ("present", {"weeks_min": 36, "weeks_max": 40, "basis": "ARO"}),
        },
    )
    exp_1 = price_exposure(bid_1, ctx, lt)
    exp_2 = price_exposure(bid_2, ctx, lt)
    lvl = level_commercial([exp_1, exp_2], [bid_1, bid_2], ctx)

    assert lvl.recommendation == "hold"
    assert lvl.recommended_bid is None
    assert any("critical term before award" in r for r in lvl.reasons)

    # Overlapping ranges (both clean, close base prices with volatility) -> HOLD
    bid_a = _make_bid(
        "bid_a",
        "Overlap A",
        {
            "base_price": ("present", {"total": 1_000_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 90}),
            "escalation": ("present", {"index": "copper", "share_pct": 25.0, "cap_pct": None, "until": "shipment"}),
            "liquidated_damages": ("present", {"rate_per_week_pct": 0.5, "cap_pct": 10.0, "excluded": False}),
            "lead_time": ("present", {"weeks_min": 38, "weeks_max": 42, "basis": "ARO"}),
        },
    )
    bid_b = _make_bid(
        "bid_b",
        "Overlap B",
        {
            "base_price": ("present", {"total": 1_015_000.0, "currency": "USD"}),
            "price_validity": ("present", {"days": 90}),
            "escalation": ("present", {"index": "none"}),
            "liquidated_damages": ("present", {"rate_per_week_pct": 0.5, "cap_pct": 10.0, "excluded": False}),
            "lead_time": ("present", {"weeks_min": 38, "weeks_max": 42, "basis": "ARO"}),
        },
    )
    lvl_ov = level_commercial(
        [price_exposure(bid_a, ctx, lt), price_exposure(bid_b, ctx, lt)],
        [bid_a, bid_b],
        ctx,
    )
    assert lvl_ov.recommendation == "hold"
    assert any("overlap" in r.lower() for r in lvl_ov.reasons)


def test_server_path_restriction() -> None:
    with pytest.raises(ValueError, match="Access denied"):
        _resolve_allowed_path("/etc/passwd")
    with pytest.raises(ValueError, match="Access denied"):
        _resolve_allowed_path("../.env")
    # Valid allowed path inside out/ (allow_missing=True)
    p = _resolve_allowed_path("out/test_pkg", allow_missing=True)
    assert p.name == "test_pkg"
