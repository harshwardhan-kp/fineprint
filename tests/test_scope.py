"""Offline unit tests for Specialists 6 & 7 (extract_scope verification, level_scope, integration, schema)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from fineprint.docs import Document, Page
from fineprint.exposure import price_exposure
from fineprint.level import level_commercial
from fineprint.report import render_report
from fineprint.schema import (
    CLAUSE_TYPES,
    CRITICAL_CLAUSE_TYPES,
    SCOPE_CATEGORIES,
    BidScope,
    BidTerms,
    Clause,
    LeadTimeForecast,
    PackageReview,
    ScopeItem,
    SourceRef,
)
from fineprint.scope import (
    _normalize_category,
    _verify_scope_items,
    apply_scope_gaps_to_exposures,
    level_scope,
)


def _src(doc_id: str, page: int, quote: str, line: int = 1, match: str = "exact") -> SourceRef:
    score = 1.0 if match == "exact" else (0.95 if match == "normalized" else 0.92)
    return SourceRef(
        doc_id=doc_id,
        page=page,
        line=line,
        quote=quote,
        match=match,  # type: ignore[arg-type]
        match_score=score,
    )


def _make_terms(
    bid_id: str,
    vendor: str,
    overrides: dict[str, tuple[str, dict[str, Any]]],
) -> BidTerms:
    src = _src(f"{bid_id}.pdf", 1, "Verified commercial term")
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


def _make_scope(bid_id: str, vendor: str, items: list[ScopeItem]) -> BidScope:
    return BidScope(
        bid_id=bid_id,
        vendor=vendor,
        doc_id=f"{bid_id}.pdf",
        items=items,
        dropped_claims=[],
        model="test-model",
        cost_usd=0.01,
        latency_s=2.0,
        cached=True,
    )


def _base_context() -> dict[str, Any]:
    return {
        "package_id": "TEST-SCOPE",
        "project": "Test Facility",
        "equipment_class": "switchgear",
        "currency": "USD",
        "quote_date": "2026-11-20",
        "expected_award_date": "2026-12-20",
        "award_date_latest": "2027-01-31",
        "need_on_site_date": "2027-11-15",
        "energization_date": "2028-02-01",
        "delay_cost_per_week": 85000,
        "assumptions": {},
    }


def test_verify_scope_items_drops_hallucinations_and_bad_prices() -> None:
    doc = Document(
        doc_id="q1.pdf",
        path="/fake/q1.pdf",
        pages=(
            Page(
                number=1,
                text=(
                    "Line 4: NETA Field Acceptance Testing — $42,000 (included).\n"
                    "Line 5: Recommended Spare Parts Kit — included.\n"
                    "Exclusions: Housekeeping pads by others."
                ),
                lines=(
                    "Line 4: NETA Field Acceptance Testing — $42,000 (included).",
                    "Line 5: Recommended Spare Parts Kit — included.",
                    "Exclusions: Housekeeping pads by others.",
                ),
            ),
        ),
    )

    raw_items = [
        # Valid exact quote + verified price
        {
            "category": "field_testing_neta",
            "label": "NETA Field Acceptance Testing",
            "status": "included",
            "price": 42000,
            "price_basis": "itemized lot",
            "quotes": ["Line 4: NETA Field Acceptance Testing — $42,000 (included)."],
            "note": "Itemized in base price.",
        },
        # Valid quote, hallucinated price -> price dropped & confidence penalized by 0.15
        {
            "category": "spare_parts",
            "label": "Recommended Spare Parts Kit",
            "status": "included",
            "price": 18500,
            "price_basis": "itemized lot",
            "quotes": ["Line 5: Recommended Spare Parts Kit — included."],
            "note": "",
        },
        # Hallucinated quote -> whole item dropped
        {
            "category": "arc_flash_study",
            "label": "Arc Flash Study",
            "status": "included",
            "price": 9000,
            "price_basis": "itemized lot",
            "quotes": ["Arc flash study completely fabricated sentence."],
            "note": "",
        },
        # Custom category normalized to other:<snake_case>
        {
            "category": "Third-Party Witness",
            "label": "Housekeeping pads",
            "status": "by_others",
            "price": None,
            "price_basis": None,
            "quotes": ["Exclusions: Housekeeping pads by others."],
            "note": "",
        },
    ]

    items, dropped = _verify_scope_items(raw_items, doc)
    by_cat = {it.category: it for it in items}

    assert set(by_cat.keys()) == {"field_testing_neta", "spare_parts", "other:third_party_witness"}
    assert by_cat["field_testing_neta"].price == 42000.0
    assert by_cat["field_testing_neta"].confidence == pytest.approx(0.95)

    assert by_cat["spare_parts"].price is None
    assert by_cat["spare_parts"].price_basis is None
    assert by_cat["spare_parts"].confidence == pytest.approx(0.80)
    assert any("spare_parts" in d and "18500" in d for d in dropped)

    assert "arc_flash_study" not in by_cat
    assert any("arc_flash_study" in d for d in dropped)

    assert _normalize_category("other: Witness Test ") == "other:witness_test"
    assert _normalize_category("SALES_TAX") == "sales_tax"
    assert len(SCOPE_CATEGORIES) == 25


def test_level_scope_peer_median_overlap_common_exclusion_and_clarifications() -> None:
    # 3 bids:
    # - field_testing_neta: A includes ($30k), B includes ($50k), C excludes -> priced gap for C (low=30k, mid=40k, high=50k)
    # - arc_flash_study: A includes (unitemized, price=None), B not_mentioned, C excludes -> unpriced gaps for B & C + 2 clarifications
    # - startup_commissioning: A includes ($20k), B excludes, C excludes.
    #     B has startup_commissioning PRESENT in BidTerms -> overlaps_term="startup_commissioning", priced=False, $0, NOT in unpriced_gaps.
    #     C has startup_commissioning SILENT in BidTerms -> NOT covered by commercial terms -> priced from A ($20k).
    # - housekeeping_pads: A by_others, B excluded, C by_others -> common exclusion, NOT a gap!
    # - spare_parts: A allowance ($10k), B optional ($12k) -> gap for B (unpriced since A is allowance, not included with price)
    #   and gap for C (not_mentioned; unpriced; no peer with status=="included" so no clarification unless included)
    scope_a = _make_scope(
        "bid_a",
        "Alpha Corp",
        [
            ScopeItem(
                category="field_testing_neta",
                label="NETA Testing",
                status="included",
                price=30000.0,
                price_basis="itemized lot",
                sources=[_src("bid_a.pdf", 2, "NETA Testing: $30,000 included")],
                confidence=0.95,
            ),
            ScopeItem(
                category="arc_flash_study",
                label="Arc Flash Study",
                status="included",
                price=None,
                sources=[_src("bid_a.pdf", 2, "Arc flash study included in base scope")],
                confidence=0.95,
            ),
            ScopeItem(
                category="startup_commissioning",
                label="Startup & Commissioning",
                status="included",
                price=20000.0,
                price_basis="itemized lot",
                sources=[_src("bid_a.pdf", 2, "Startup & Commissioning: $20,000 included")],
                confidence=0.95,
            ),
            ScopeItem(
                category="housekeeping_pads",
                label="Concrete pads",
                status="by_others",
                sources=[_src("bid_a.pdf", 3, "Concrete housekeeping pads by others")],
                confidence=0.95,
            ),
            ScopeItem(
                category="spare_parts",
                label="Spare parts allowance",
                status="allowance",
                price=10000.0,
                price_basis="allowance",
                sources=[_src("bid_a.pdf", 2, "Spare parts allowance: $10,000")],
                confidence=0.95,
            ),
        ],
    )
    scope_b = _make_scope(
        "bid_b",
        "Beta Inc",
        [
            ScopeItem(
                category="field_testing_neta",
                label="Field Acceptance Testing",
                status="included",
                price=50000.0,
                price_basis="itemized lot",
                sources=[_src("bid_b.pdf", 1, "Field Acceptance Testing: $50,000")],
                confidence=0.95,
            ),
            ScopeItem(
                category="startup_commissioning",
                label="Commissioning",
                status="excluded",
                sources=[_src("bid_b.pdf", 3, "Commissioning excluded; $2,400/day")],
                confidence=0.95,
            ),
            ScopeItem(
                category="housekeeping_pads",
                label="Housekeeping pads",
                status="excluded",
                sources=[_src("bid_b.pdf", 3, "Housekeeping pads excluded")],
                confidence=0.95,
            ),
            ScopeItem(
                category="spare_parts",
                label="Spare parts option",
                status="optional",
                price=12000.0,
                price_basis="optional adder",
                sources=[_src("bid_b.pdf", 2, "Optional spare parts kit: add $12,000")],
                confidence=0.95,
            ),
        ],
    )
    scope_c = _make_scope(
        "bid_c",
        "Gamma LLC",
        [
            ScopeItem(
                category="field_testing_neta",
                label="NETA Field Tests",
                status="excluded",
                sources=[_src("bid_c.pdf", 4, "NETA field tests are excluded")],
                confidence=0.95,
            ),
            ScopeItem(
                category="arc_flash_study",
                label="Arc Flash Analysis",
                status="excluded",
                sources=[_src("bid_c.pdf", 4, "Arc flash analysis excluded")],
                confidence=0.95,
            ),
            ScopeItem(
                category="startup_commissioning",
                label="Startup",
                status="excluded",
                sources=[_src("bid_c.pdf", 4, "Startup excluded")],
                confidence=0.95,
            ),
            ScopeItem(
                category="housekeeping_pads",
                label="Pads",
                status="by_others",
                sources=[_src("bid_c.pdf", 4, "Pads by buyer")],
                confidence=0.95,
            ),
        ],
    )

    terms_a = _make_terms("bid_a", "Alpha Corp", {"startup_commissioning": ("present", {"included": True})})
    terms_b = _make_terms(
        "bid_b",
        "Beta Inc",
        {"startup_commissioning": ("present", {"included": False, "rate_per_day": 2400.0})},
    )
    terms_c = _make_terms("bid_c", "Gamma LLC", {})  # startup_commissioning silent

    sl = level_scope([scope_a, scope_b, scope_c], [terms_a, terms_b, terms_c], _base_context())

    # Ordering: 3-mention categories first (alphabetical), then 2-mention categories
    assert sl.categories[:3] == ["field_testing_neta", "housekeeping_pads", "startup_commissioning"]
    assert sl.categories[3:] == ["arc_flash_study", "spare_parts"]

    # Common exclusion: housekeeping_pads appears in matrix but produces ZERO gaps
    assert "housekeeping_pads" in sl.matrix
    assert not any(g.category == "housekeeping_pads" for g in sl.gaps)

    # Peer median pricing for C on field_testing_neta: median(30k, 50k) = 40k
    gap_c_neta = next(g for g in sl.gaps if g.bid_id == "bid_c" and g.category == "field_testing_neta")
    assert gap_c_neta.priced is True
    assert gap_c_neta.usd_low == 30000.0
    assert gap_c_neta.usd_mid == 40000.0
    assert gap_c_neta.usd_high == 50000.0
    assert "2 peer bids" in gap_c_neta.basis
    assert len(gap_c_neta.peer_sources) == 2

    # Overlap with commercial terms for B on startup_commissioning -> $0, overlaps_term set
    gap_b_start = next(g for g in sl.gaps if g.bid_id == "bid_b" and g.category == "startup_commissioning")
    assert gap_b_start.priced is False
    assert gap_b_start.overlaps_term == "startup_commissioning"
    assert gap_b_start.usd_mid is None
    assert "covered by commercial terms (startup_commissioning)" in gap_b_start.basis
    assert "startup_commissioning" not in sl.per_bid["bid_b"]["unpriced_gaps"]

    # C has startup_commissioning silent in BidTerms -> priced from peer A ($20k)
    gap_c_start = next(g for g in sl.gaps if g.bid_id == "bid_c" and g.category == "startup_commissioning")
    assert gap_c_start.priced is True
    assert gap_c_start.overlaps_term is None
    assert gap_c_start.usd_low == 20000.0
    assert gap_c_start.usd_mid == 20000.0
    assert gap_c_start.usd_high == 20000.0

    # Per-bid sums for C: 30k+20k=50k low, 40k+20k=60k mid, 50k+20k=70k high
    assert sl.per_bid["bid_c"]["priced_gap_low"] == 50000.0
    assert sl.per_bid["bid_c"]["priced_gap_mid"] == 60000.0
    assert sl.per_bid["bid_c"]["priced_gap_high"] == 70000.0
    assert "arc_flash_study" in sl.per_bid["bid_c"]["unpriced_gaps"]

    # Clarifications: B (not_mentioned) and C (excluded) for arc_flash_study
    clar_map = {(c.bid_id, c.clause_type): c for c in sl.clarifications}
    assert ("bid_b", "arc_flash_study") in clar_map
    assert clar_map[("bid_b", "arc_flash_study")].source is None
    assert "Alpha Corp" in clar_map[("bid_b", "arc_flash_study")].question

    assert ("bid_c", "arc_flash_study") in clar_map
    assert clar_map[("bid_c", "arc_flash_study")].source is not None
    assert clar_map[("bid_c", "arc_flash_study")].source.page == 4


def test_apply_scope_gaps_updates_exposure_and_does_not_force_hold_alone() -> None:
    ctx = _base_context()
    lt = LeadTimeForecast(
        equipment_class="switchgear",
        quoted_weeks=[36, 40],
        p10_weeks=38.0,
        p50_weeks=42.0,
        p90_weeks=46.0,
        ship_date_p10=date(2027, 9, 12),
        ship_date_p50=date(2027, 10, 10),
        ship_date_p90=date(2027, 11, 7),
        method="split_conformal_ratio",
        coverage_heldout=0.80,
        n_history=40,
        drivers=[],
        sources=["test.csv"],
    )
    clean_terms = {
        "price_validity": ("present", {"days": 90}),
        "escalation": ("present", {"index": "none"}),
        "liquidated_damages": ("present", {"rate_per_week_pct": 0.5, "cap_pct": 10.0, "excluded": False}),
        "lead_time": ("present", {"weeks_min": 36, "weeks_max": 40, "basis": "ARO"}),
    }
    bid_a = _make_terms("bid_a", "Vendor A", {**clean_terms, "base_price": ("present", {"total": 1_000_000.0, "currency": "USD"})})
    bid_b = _make_terms("bid_b", "Vendor B", {**clean_terms, "base_price": ("present", {"total": 1_060_000.0, "currency": "USD"})})

    # Bid A has an unpriced scope gap (training not mentioned) and Bid B has a priced scope gap ($90k)
    scope_a = _make_scope(
        "bid_a",
        "Vendor A",
        [
            ScopeItem(
                category="field_testing_neta",
                label="NETA Testing",
                status="included",
                price=90000.0,
                price_basis="itemized lot",
                sources=[_src("bid_a.pdf", 2, "NETA Testing: $90,000")],
                confidence=0.95,
            )
        ],
    )
    scope_b = _make_scope(
        "bid_b",
        "Vendor B",
        [
            ScopeItem(
                category="field_testing_neta",
                label="NETA Testing",
                status="excluded",
                sources=[_src("bid_b.pdf", 2, "NETA Testing excluded")],
                confidence=0.95,
            ),
            ScopeItem(
                category="training",
                label="Operator training",
                status="included",
                price=None,
                sources=[_src("bid_b.pdf", 2, "Operator training included")],
                confidence=0.95,
            ),
        ],
    )

    sl = level_scope([scope_a, scope_b], [bid_a, bid_b], ctx)
    exp_a = price_exposure(bid_a, ctx, lt)
    exp_b = price_exposure(bid_b, ctx, lt)
    updated = apply_scope_gaps_to_exposures([exp_a, exp_b], sl, [scope_a, scope_b])
    up_a, up_b = updated[0], updated[1]

    # Bid A has unpriced scope gap "scope: training" -> still awarded (unpriced scope gaps do NOT force HOLD)
    assert "scope: training" in up_a.unpriced_risks
    # Bid B has priced scope_gap item of $90,000 added to exposure totals
    sg_item = next(it for it in up_b.items if it.type == "scope_gap")
    assert sg_item.clause_id == "bid_b:scope:field_testing_neta"
    assert sg_item.usd_p50 == 90000.0
    assert sg_item.inputs[0].origin == "document"
    assert sg_item.inputs[0].source is not None
    assert up_b.total_p50 == pytest.approx(exp_b.total_p50 + 90000.0)
    assert up_b.adjusted_p50 == pytest.approx(exp_b.adjusted_p50 + 90000.0)

    lvl = level_commercial(updated, [bid_a, bid_b], ctx)
    assert lvl.recommendation == "award"
    assert lvl.recommended_bid == "bid_a"

    # Schema round-trip WITH scope and WITHOUT scope (backward compatibility)
    rev_with_scope = PackageReview(
        package_id=ctx["package_id"],
        context=ctx,
        bids=[bid_a, bid_b],
        exposures=updated,
        level=lvl,
        run={"model": "test", "cost_usd": 0.02, "scope_cost_usd": 0.02, "latency_s": 0.1},
        scope=sl,
        scope_bids=[scope_a, scope_b],
    )
    restored = PackageReview.model_validate_json(rev_with_scope.model_dump_json())
    assert restored == rev_with_scope

    # Old review.json format without scope / scope_bids still validates cleanly
    legacy_payload = rev_with_scope.model_dump(mode="json")
    legacy_payload.pop("scope")
    legacy_payload.pop("scope_bids")
    legacy_rev = PackageReview.model_validate(legacy_payload)
    assert legacy_rev.scope is None
    assert legacy_rev.scope_bids == []

    # Report renders cleanly both with and without scope
    html_with = render_report(rev_with_scope)
    assert "<!DOCTYPE html>" in html_with
    assert "Scope leveling" in html_with
    assert "Scope gaps" in html_with
    assert "Scope clarification drafts" in html_with
    assert "http://" not in html_with and "https://" not in html_with

    html_without = render_report(legacy_rev)
    assert "<!DOCTYPE html>" in html_without
    assert "Scope leveling" not in html_without


def test_mcp_server_exposes_scope_tools() -> None:
    import json
    from fineprint.server import describe_suite, level_scope as mcp_level_scope

    meta = describe_suite()
    tool_names = {t["name"] for t in meta["tools"]}
    assert "extract_scope" in tool_names
    assert "level_scope" in tool_names
    assert len(meta["scope_categories"]) == 25

    s1 = _make_scope(
        "b1",
        "Vendor 1",
        [
            ScopeItem(
                category="spare_parts",
                label="Spare parts",
                status="included",
                price=15000.0,
                price_basis="itemized lot",
                sources=[_src("b1.pdf", 1, "Spare parts $15,000")],
                confidence=0.95,
            )
        ],
    )
    s2 = _make_scope(
        "b2",
        "Vendor 2",
        [
            ScopeItem(
                category="spare_parts",
                label="Spare parts",
                status="excluded",
                sources=[_src("b2.pdf", 1, "Spare parts excluded")],
                confidence=0.95,
            )
        ],
    )
    t1 = _make_terms("b1", "Vendor 1", {})
    t2 = _make_terms("b2", "Vendor 2", {})
    out = mcp_level_scope(
        json.dumps([s1.model_dump(mode="json"), s2.model_dump(mode="json")]),
        json.dumps([t1.model_dump(mode="json"), t2.model_dump(mode="json")]),
        json.dumps(_base_context()),
    )
    assert out["package_id"] == "TEST-SCOPE"
    assert out["per_bid"]["b2"]["priced_gap_mid"] == 15000.0
