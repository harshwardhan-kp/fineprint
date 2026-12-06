"""Commercial bid leveling, award/hold decisioning, and deterministic clarification drafts."""

from __future__ import annotations

from typing import Any

from fineprint.schema import (
    CLAUSE_LABELS,
    BidExposure,
    BidTerms,
    Clarification,
    Clause,
    LevelResult,
    Ranking,
    SourceRef,
)

_FIRM_ESCALATION_MARKERS = {"none", "fixed", "firm", "n/a", "no escalation", "firm fixed"}


def _cite_text(src: SourceRef | None) -> str:
    if src is None:
        return ""
    loc = f"{src.doc_id}, p. {src.page}" + (f", line {src.line}" if src.line else "")
    snippet = src.quote.replace("\n", " ").strip()
    if len(snippet) > 160:
        snippet = snippet[:157] + "..."
    return f" (Ref: {loc} — \"{snippet}\")"


def _is_uncapped_escalation(clause: Clause) -> bool:
    if clause.type != "escalation" or clause.status != "present":
        return False
    idx = str(clause.params.get("index") or "").strip().lower()
    if idx in _FIRM_ESCALATION_MARKERS:
        return False
    if not idx:
        text = (clause.note + " " + " ".join(s.quote for s in clause.sources)).lower()
        if any(p in text for p in ("firm fixed", "not subject to escalation", "no escalation")):
            return False
    return clause.params.get("cap_pct") is None


def _build_clarifications(bids: list[BidTerms]) -> list[Clarification]:
    """Deterministic template-based clarification questions (never sent automatically)."""
    drafts: list[Clarification] = []

    for bid in bids:
        vendor_label = bid.vendor or bid.bid_id
        for clause in bid.clauses:
            src = clause.sources[0] if clause.sources else None
            cite = _cite_text(src)
            label = CLAUSE_LABELS.get(clause.type, clause.type)

            # 1. Silent or ambiguous critical clauses
            if clause.critical and clause.status in {"silent", "ambiguous"}:
                if clause.status == "silent":
                    question_map = {
                        "base_price": (
                            f"Dear {vendor_label}, your quotation does not clearly state a firm total lump-sum base price. "
                            "Please confirm the all-in lump-sum base price and currency in writing."
                        ),
                        "price_validity": (
                            f"Dear {vendor_label}, your quotation is silent on price validity. "
                            "Please confirm in writing how many days from quote date your pricing remains valid "
                            "(and whether you can hold pricing through our planned award window)."
                        ),
                        "escalation": (
                            f"Dear {vendor_label}, your quotation does not address price escalation. "
                            "Please confirm in writing that pricing is firm and fixed through delivery with no "
                            "commodity or index-based escalation."
                        ),
                        "liquidated_damages": (
                            f"Dear {vendor_label}, your quotation is silent on liquidated damages for late delivery. "
                            "Please confirm acceptance of standard schedule liquidated damages (0.5% per week, capped at 10% of order value)."
                        ),
                        "lead_time": (
                            f"Dear {vendor_label}, your quotation does not state a delivery lead time. "
                            "Please confirm your committed fabrication and shipment lead time in weeks and specify whether "
                            "the clock starts ARO or after approved submittal drawings."
                        ),
                    }
                    question = question_map.get(
                        clause.type,
                        f"Dear {vendor_label}, your quotation is silent on {label}. Please clarify your terms in writing.",
                    )
                    why = f"Critical clause '{clause.type}' is silent (unpriced commercial risk)."
                else:
                    question = (
                        f"Dear {vendor_label}, your quotation contains unclear or conflicting language regarding {label}{cite}. "
                        "Please provide a single unambiguous written confirmation of this term before award."
                    )
                    why = f"Critical clause '{clause.type}' is ambiguous and requires written clarification prior to award."

                drafts.append(
                    Clarification(
                        bid_id=bid.bid_id,
                        clause_type=clause.type,
                        question=question,
                        why=why,
                        source=src,
                    )
                )

            # 2. Uncapped escalation
            elif _is_uncapped_escalation(clause):
                idx = clause.params.get("index") or "commodity/index"
                question = (
                    f"Dear {vendor_label}, your quotation includes an uncapped {idx} escalation clause{cite}. "
                    "Please provide either (a) a firm-fixed price option with escalation removed, or "
                    "(b) a hard maximum escalation cap (e.g., 3%–5% of base price) and explicit material share percentage."
                )
                why = "Uncapped escalation exposes buyer to open-ended commodity price risk through shipment."
                drafts.append(
                    Clarification(
                        bid_id=bid.bid_id,
                        clause_type=clause.type,
                        question=question,
                        why=why,
                        source=src,
                    )
                )

            # 3. Explicitly excluded liquidated damages
            elif clause.type == "liquidated_damages" and clause.status == "present" and clause.params.get("excluded") is True:
                question = (
                    f"Dear {vendor_label}, your quotation explicitly excludes liquidated damages{cite}. "
                    "Given project schedule sensitivity, please confirm whether you will accept liquidated damages "
                    "at 0.5% per week capped at 10% (or provide your best counterproposal and associated price impact)."
                )
                why = "Liquidated damages are excluded, leaving the buyer uncompensated for delivery delays."
                drafts.append(
                    Clarification(
                        bid_id=bid.bid_id,
                        clause_type=clause.type,
                        question=question,
                        why=why,
                        source=src,
                    )
                )

    return drafts


def level_commercial(
    exposures: list[BidExposure],
    bids: list[BidTerms],
    context: dict[str, Any],
) -> LevelResult:
    """Rank bids by risk-adjusted P50, decide award vs hold, and draft clarifications."""
    package_id = str(context.get("package_id") or "PACKAGE")
    bids_by_id: dict[str, BidTerms] = {b.bid_id: b for b in bids}

    # Rank bids: valid base price first, then ascending adjusted_p50, then bid_id
    ordered = sorted(
        exposures,
        key=lambda e: (e.base_price is None, e.adjusted_p50, e.bid_id),
    )

    ranking: list[Ranking] = [
        Ranking(
            bid_id=e.bid_id,
            rank=idx,
            base_price=e.base_price,
            adjusted_p10=e.adjusted_p10,
            adjusted_p50=e.adjusted_p50,
            adjusted_p90=e.adjusted_p90,
        )
        for idx, e in enumerate(ordered, start=1)
    ]

    # Paper-lowest bid (by raw base_price)
    priced = [e for e in exposures if e.base_price is not None]
    paper_lowest_bid: str | None = None
    if priced:
        paper_lowest = min(priced, key=lambda e: (float(e.base_price or 0.0), e.bid_id))
        paper_lowest_bid = paper_lowest.bid_id

    best = ranking[0] if ranking else None
    flipped = bool(paper_lowest_bid is not None and best is not None and paper_lowest_bid != best.bid_id)

    # Collect all human-review flags across the package
    needs_human: list[str] = []
    for b in bids:
        for c in b.clauses:
            if c.needs_human:
                needs_human.append(f"{c.clause_id} ({c.status}, conf={c.confidence:.2f})")

    # Check award vs hold criteria (SPEC.md)
    hold_reasons: list[str] = []
    if best is None or best.base_price is None:
        hold_reasons.append("No bid has a verified base price.")
    else:
        best_terms = bids_by_id.get(best.bid_id)
        best_critical_flags: list[str] = []
        if best_terms is not None:
            for c in best_terms.clauses:
                if c.critical and c.needs_human:
                    best_critical_flags.append(
                        f"{c.type.replace('_', ' ')} is {c.status} (confidence {c.confidence:.0%})"
                    )

        if best_critical_flags:
            hold_reasons.append(
                f"Top-ranked bid {getattr(best_terms, 'vendor', None) or best.bid_id} needs a person to confirm "
                "a critical term before award: "
                + ", ".join(best_critical_flags)
                + "."
            )

        if len(ranking) >= 2:
            runner_up = ranking[1]
            if runner_up.base_price is not None and best.adjusted_p90 >= runner_up.adjusted_p50:
                hold_reasons.append(
                    f"Risk ranges overlap: {getattr(bids_by_id.get(best.bid_id), 'vendor', None) or best.bid_id} P90 (${best.adjusted_p90:,.0f}) "
                    f">= runner-up {getattr(bids_by_id.get(runner_up.bid_id), 'vendor', None) or runner_up.bid_id} P50 (${runner_up.adjusted_p50:,.0f})."
                )

    names = {b.bid_id: (b.vendor or b.bid_id) for b in bids}

    def nm(bid_id: str | None) -> str:
        return names.get(bid_id, bid_id) if bid_id else "n/a"

    reasons: list[str] = []
    if not hold_reasons and best is not None:
        recommendation = "award"
        recommended_bid: str | None = best.bid_id
        if len(ranking) >= 2:
            runner_up = ranking[1]
            margin = runner_up.adjusted_p50 - best.adjusted_p90
            reasons.append(
                f"{nm(best.bid_id)} clears runner-up {nm(runner_up.bid_id)}: "
                f"best P90 (${best.adjusted_p90:,.0f}) < runner-up P50 (${runner_up.adjusted_p50:,.0f}) "
                f"by ${margin:,.0f}."
            )
        else:
            reasons.append(f"Single bid {nm(best.bid_id)} verified with adjusted P50 ${best.adjusted_p50:,.0f}.")
        reasons.append(f"{nm(best.bid_id)} has no critical clauses flagged for human review.")
        if flipped and paper_lowest_bid is not None:
            reasons.append(
                f"Ranking flipped vs cover-sheet price: {nm(paper_lowest_bid)} was lowest on paper, "
                f"but {nm(best.bid_id)} is lowest on a risk-adjusted basis."
            )
    else:
        recommendation = "hold"
        recommended_bid = None
        reasons.extend(hold_reasons)
        if flipped and best is not None and paper_lowest_bid is not None:
            reasons.append(
                f"Ranking flipped vs cover-sheet price: {nm(paper_lowest_bid)} was lowest on paper, "
                f"while {nm(best.bid_id)} currently ranks #1 at adjusted P50 (${best.adjusted_p50:,.0f})."
            )

    clarifications = _build_clarifications(bids)

    return LevelResult(
        package_id=package_id,
        ranking=ranking,
        recommendation=recommendation,  # type: ignore[arg-type]
        recommended_bid=recommended_bid,
        reasons=reasons,
        paper_lowest_bid=paper_lowest_bid,
        flipped=flipped,
        clarifications=clarifications,
        needs_human=needs_human,
    )
