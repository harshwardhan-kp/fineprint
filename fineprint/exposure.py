"""Deterministic Monte Carlo commercial risk pricing (price_exposure)."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from typing import Any

from fineprint.schema import (
    BidExposure,
    BidTerms,
    Clause,
    ClauseExposure,
    Input,
    LeadTimeForecast,
    SourceRef,
)

MONTE_CARLO_SEED = 42
MONTE_CARLO_N = 4000

REF_LD_RATE_PER_WEEK = 0.005  # 0.5% / week
REF_LD_CAP_PCT = 0.10  # 10% cap
TRANSIT_WEEKS = 2.0

_FIRM_ESCALATION_MARKERS = {"none", "fixed", "firm", "n/a", "no escalation", "firm fixed"}


def _pct_to_frac(val: float) -> float:
    """Convert percentage-point parameter (e.g. 15 -> 0.15, 0.5 -> 0.005) to decimal fraction."""
    return float(val) / 100.0


def _quantile_sorted(sorted_vals: list[float], q: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_vals[0]
    q = min(1.0, max(0.0, q))
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _p10_p50_p90(samples: list[float]) -> tuple[float, float, float]:
    s = sorted(samples)
    return (
        round(_quantile_sorted(s, 0.10), 2),
        round(_quantile_sorted(s, 0.50), 2),
        round(_quantile_sorted(s, 0.90), 2),
    )


def _parse_date(val: Any, default: date) -> date:
    if isinstance(val, date):
        return val
    if isinstance(val, str) and val.strip():
        try:
            return date.fromisoformat(val.strip()[:10])
        except ValueError:
            return default
    return default


def _first_source(clause: Clause | None) -> SourceRef | None:
    if clause and clause.sources:
        return clause.sources[0]
    return None


def _is_firm_escalation(clause: Clause) -> bool:
    idx = str(clause.params.get("index") or "").strip().lower()
    if idx in _FIRM_ESCALATION_MARKERS:
        return True
    if not idx and clause.status == "present":
        text = (clause.note + " " + " ".join(s.quote for s in clause.sources)).lower()
        if any(
            phrase in text
            for phrase in (
                "firm fixed",
                "firm and fixed",
                "not subject to escalation",
                "no escalation",
                "prices are firm",
                "price is firm",
            )
        ):
            return True
    return False


def _match_commodities(index_str: str, assumptions: dict[str, Any]) -> tuple[str, float, float, float]:
    """Match an escalation index description to (label, share, annual_vol, annual_drift)."""
    shares: dict[str, float] = {
        k.lower(): float(v) for k, v in (assumptions.get("commodity_share") or {}).items()
    }
    vols: dict[str, float] = {
        k.lower(): float(v) for k, v in (assumptions.get("commodity_annual_vol") or {}).items()
    }
    drifts: dict[str, float] = {
        k.lower(): float(v) for k, v in (assumptions.get("commodity_annual_drift") or {}).items()
    }

    idx = (index_str or "").lower()
    aliases: dict[str, tuple[str, ...]] = {
        "copper": ("copper", "comex", "lme", "cu"),
        "steel": ("steel", "cru", "hrc", "ferrous", "electrical steel", "silicon steel"),
        "aluminum": ("aluminum", "aluminium"),
    }

    matched: list[str] = []
    for k in shares:
        keys = aliases.get(k, (k,))
        if any(tok in idx for tok in keys):
            matched.append(k)

    if len(matched) == 1:
        k = matched[0]
        return (
            k,
            shares[k],
            vols.get(k, 0.20),
            drifts.get(k, 0.03),
        )

    if len(matched) > 1 or any(tok in idx for tok in ("metal", "commodity", "material")):
        keys_to_use = matched if matched else list(shares.keys())
        if keys_to_use:
            total_share = sum(shares[k] for k in keys_to_use)
            w_sum = total_share or 1.0
            vol = sum(shares[k] * vols.get(k, 0.20) for k in keys_to_use) / w_sum
            drift = sum(shares[k] * drifts.get(k, 0.03) for k in keys_to_use) / w_sum
            return ("+".join(keys_to_use), min(1.0, total_share), vol, drift)

    # General industrial index (PPI / CPI / BLS / unspecified)
    if shares:
        total_share = min(1.0, sum(shares.values()))
        avg_vol = sum(vols.values()) / max(1, len(vols)) if vols else 0.14
        avg_drift = sum(drifts.values()) / max(1, len(drifts)) if drifts else 0.03
        # PPI/CPI indices are typically broader & somewhat less volatile than raw spot metals
        if any(tok in idx for tok in ("ppi", "cpi", "bls", "producer price", "consumer price")):
            avg_vol = min(avg_vol, 0.12)
        return (index_str or "general_index", total_share, avg_vol, avg_drift)

    return (index_str or "general_index", 0.25, 0.16, 0.03)


def _is_freight_excluded(clause: Clause) -> bool:
    fi = clause.params.get("freight_included")
    if fi is False:
        return True
    if fi is True:
        return False
    inc = str(clause.params.get("incoterm_or_fob") or "").lower()
    if any(tok in inc for tok in ("destination", "ddp", "dap", "jobsite", "job site", "delivered")):
        return False
    if any(tok in inc for tok in ("origin", "factory", "plant", "works", "exw", "shipping point", "fca")):
        return True
    return False


def _sample_triangular(rng: random.Random, lo: float, mode: float, hi: float) -> float:
    lo = max(0.0, lo)
    hi = max(lo, hi)
    mode = min(hi, max(lo, mode))
    if hi <= lo:
        return mode
    return rng.triangular(lo, hi, mode)


def price_exposure(
    bid_terms: BidTerms,
    context: dict[str, Any],
    lead_time: LeadTimeForecast | None = None,
    *,
    median_labor_rate: float | None = None,
    n_samples: int = MONTE_CARLO_N,
    seed: int = MONTE_CARLO_SEED,
) -> BidExposure:
    """Compute P10/P50/P90 dollar risk exposure per clause and total risk-adjusted price."""
    rng = random.Random(seed)
    clauses_by_type: dict[str, Clause] = {c.type: c for c in bid_terms.clauses}
    assumptions: dict[str, Any] = context.get("assumptions") or {}

    today = date.today()
    quote_date = _parse_date(context.get("quote_date"), today)
    expected_award_date = _parse_date(context.get("expected_award_date"), quote_date + timedelta(days=30))
    award_date_latest = _parse_date(context.get("award_date_latest"), expected_award_date + timedelta(days=30))
    if award_date_latest < expected_award_date:
        award_date_latest = expected_award_date
    need_on_site_date = _parse_date(context.get("need_on_site_date"), expected_award_date + timedelta(days=330))
    energization_date = _parse_date(context.get("energization_date"), need_on_site_date + timedelta(days=75))
    delay_cost_per_week = float(context.get("delay_cost_per_week") or 0.0)

    # Extract base price
    bp_clause = clauses_by_type.get("base_price")
    base_price: float | None = None
    unpriced_risks: list[str] = []

    if bp_clause and bp_clause.status == "present" and bp_clause.params.get("total") is not None:
        base_price = float(bp_clause.params["total"])
    else:
        unpriced_risks.append("base_price: missing or unverified base price")

    base = base_price or 0.0

    # Pre-sample lead time (weeks from expected_award_date to shipment)
    if lead_time is not None:
        lt_p10, lt_p50, lt_p90 = lead_time.p10_weeks, lead_time.p50_weeks, lead_time.p90_weeks
    else:
        lt_p10, lt_p50, lt_p90 = 36.0, 48.0, 62.0

    ship_weeks_samples = [_sample_triangular(rng, lt_p10, lt_p50, lt_p90) for _ in range(n_samples)]
    ship_days_from_award = [w * 7.0 for w in ship_weeks_samples]
    award_minus_quote_days = max(0.0, float((expected_award_date - quote_date).days))

    items: list[ClauseExposure] = []
    total_samples = [0.0] * n_samples

    def _record(item: ClauseExposure, samples: list[float] | None = None) -> None:
        items.append(item)
        if samples is not None:
            for i in range(n_samples):
                total_samples[i] += samples[i]

    # 1. escalation
    esc = clauses_by_type.get("escalation")
    if esc is None or esc.status == "silent":
        unpriced_risks.append("escalation: silent (unclear if price is firm or subject to escalation)")
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:escalation",
                type="escalation",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Silent critical clause — unpriced risk ($0 assumed; requires vendor clarification).",
                inputs=[],
                unpriced=True,
                note="Document does not state whether pricing is firm or subject to escalation.",
            )
        )
    elif _is_firm_escalation(esc):
        src = _first_source(esc)
        _record(
            ClauseExposure(
                clause_id=esc.clause_id,
                type="escalation",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Firm fixed price — no escalation exposure ($0).",
                inputs=[Input(name="escalation_index", value=esc.params.get("index") or "none", origin="document", source=src)],
                unpriced=False,
                note="Vendor states firm/fixed pricing without escalation.",
            )
        )
    elif esc.status == "ambiguous" and not esc.params.get("index") and esc.params.get("share_pct") is None:
        unpriced_risks.append("escalation: ambiguous (unable to quantify without clarification)")
        src = _first_source(esc)
        _record(
            ClauseExposure(
                clause_id=esc.clause_id,
                type="escalation",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Ambiguous critical clause — unpriced risk ($0 assumed; requires vendor clarification).",
                inputs=[Input(name="status", value="ambiguous", origin="document", source=src)],
                unpriced=True,
                note=esc.note or "Escalation wording is ambiguous.",
            )
        )
    else:
        src = _first_source(esc)
        idx_str = str(esc.params.get("index") or "commodity")
        comm_label, def_share, vol, drift = _match_commodities(idx_str, assumptions)

        inputs: list[Input] = [
            Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
            Input(name="index", value=idx_str, origin="document", source=src),
        ]

        if esc.params.get("share_pct") is not None:
            raw_share = float(esc.params["share_pct"])
            share_pct = _pct_to_frac(raw_share)
            inputs.append(Input(name="share_pct", value=f"{raw_share:g}%", origin="document", source=src))
        else:
            share_pct = def_share
            inputs.append(Input(name=f"commodity_share[{comm_label}]", value=round(share_pct, 4), origin="assumption"))

        if esc.params.get("trigger_pct") is not None:
            raw_trig = float(esc.params["trigger_pct"])
            trigger_pct = _pct_to_frac(raw_trig)
            inputs.append(Input(name="trigger_pct", value=f"{raw_trig:g}%", origin="document", source=src))
        else:
            trigger_pct = 0.0

        cap_pct: float | None = (
            _pct_to_frac(float(esc.params["cap_pct"])) if esc.params.get("cap_pct") is not None else None
        )
        if cap_pct is not None:
            inputs.append(Input(name="cap_pct", value=f"{float(esc.params['cap_pct']):g}%", origin="document", source=src))
        else:
            inputs.append(Input(name="cap_pct", value="uncapped", origin="document", source=src))

        until_str = str(esc.params.get("until") or "shipment").lower()
        inputs.append(Input(name="until", value=esc.params.get("until") or "shipment", origin="document" if esc.params.get("until") else "assumption", source=src if esc.params.get("until") else None))
        inputs.append(Input(name=f"commodity_annual_drift[{comm_label}]", value=round(drift, 4), origin="assumption"))
        inputs.append(Input(name=f"commodity_annual_vol[{comm_label}]", value=round(vol, 4), origin="assumption"))
        if lead_time is not None:
            inputs.append(
                Input(
                    name="lead_time_weeks_p10_p50_p90",
                    value=[lt_p10, lt_p50, lt_p90],
                    origin="forecast",
                )
            )

        samples = []
        for i in range(n_samples):
            if any(tok in until_str for tok in ("order", "award", "po")):
                days_exposed = award_minus_quote_days
            elif any(tok in until_str for tok in ("delivery", "site", "receipt")):
                days_exposed = award_minus_quote_days + ship_days_from_award[i] + TRANSIT_WEEKS * 7.0
            else:
                days_exposed = award_minus_quote_days + ship_days_from_award[i]

            t_yrs = max(0.0, days_exposed / 365.25)
            if t_yrs > 0.0 and vol > 0.0:
                change = rng.lognormvariate(drift * t_yrs, vol * math.sqrt(t_yrs)) - 1.0
            else:
                change = max(0.0, math.exp(drift * t_yrs) - 1.0)
            raw_exp = base * share_pct * max(0.0, change - trigger_pct)
            if cap_pct is not None:
                raw_exp = min(raw_exp, base * cap_pct)
            samples.append(raw_exp)

        p10, p50, p90 = _p10_p50_p90(samples)
        cap_desc = f"min(..., base × {cap_pct*100:.1f}% cap)" if cap_pct is not None else "UNCAPPED"
        formula = (
            f"base × share_pct ({share_pct*100:.1f}%) × max(0, lognormal(drift={drift:.2f}t, "
            f"vol={vol:.2f}√t) − 1 − trigger={trigger_pct*100:.1f}%) [{cap_desc}]; t = quote→{until_str}"
        )
        _record(
            ClauseExposure(
                clause_id=esc.clause_id,
                type="escalation",
                usd_p10=p10,
                usd_p50=p50,
                usd_p90=p90,
                formula=formula,
                inputs=inputs,
                unpriced=False,
                note=("Uncapped escalation exposure." if cap_pct is None else f"Escalation capped at {cap_pct*100:.1f}% of base."),
            ),
            samples,
        )

    # 2. price_validity
    val = clauses_by_type.get("price_validity")
    if val is None or val.status == "silent":
        unpriced_risks.append("price_validity: silent (unknown quote expiration)")
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:price_validity",
                type="price_validity",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Silent critical clause — unpriced risk ($0 assumed; confirm quote validity).",
                inputs=[],
                unpriced=True,
                note="Document does not specify quote validity period.",
            )
        )
    else:
        src = _first_source(val)
        expiry_dt: date | None = None
        val_inputs: list[Input] = [
            Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
            Input(name="quote_date", value=quote_date.isoformat(), origin="assumption"),
            Input(name="expected_award_date", value=expected_award_date.isoformat(), origin="assumption"),
            Input(name="award_date_latest", value=award_date_latest.isoformat(), origin="assumption"),
        ]
        if val.params.get("expiry_date"):
            expiry_dt = _parse_date(val.params["expiry_date"], quote_date)
            val_inputs.append(Input(name="expiry_date", value=expiry_dt.isoformat(), origin="document", source=src))
        elif val.params.get("days") is not None:
            days = int(val.params["days"])
            expiry_dt = quote_date + timedelta(days=days)
            val_inputs.append(Input(name="validity_days", value=days, origin="document", source=src))

        if expiry_dt is None:
            unpriced_risks.append("price_validity: ambiguous (no verifiable expiry date or day count)")
            _record(
                ClauseExposure(
                    clause_id=val.clause_id,
                    type="price_validity",
                    usd_p10=0.0,
                    usd_p50=0.0,
                    usd_p90=0.0,
                    formula="Ambiguous validity term — unpriced risk ($0 assumed).",
                    inputs=val_inputs,
                    unpriced=True,
                    note=val.note or "Could not verify validity days or expiry date.",
                )
            )
        else:
            req_lo, req_hi = [float(x) for x in assumptions.get("requote_uplift_pct", [0.02, 0.06])]
            val_inputs.append(Input(name="requote_uplift_pct", value=[req_lo, req_hi], origin="assumption"))

            award_span = max(0.0, float((award_date_latest - expected_award_date).days))
            samples = []
            expired_hits = 0
            for _ in range(n_samples):
                off = rng.uniform(0.0, award_span) if award_span > 0 else 0.0
                aw_dt = expected_award_date + timedelta(days=off)
                if aw_dt > expiry_dt:
                    expired_hits += 1
                    samples.append(base * rng.uniform(req_lo, req_hi))
                else:
                    samples.append(0.0)
            p_exp = expired_hits / n_samples
            p10, p50, p90 = _p10_p50_p90(samples)
            _record(
                ClauseExposure(
                    clause_id=val.clause_id,
                    type="price_validity",
                    usd_p10=p10,
                    usd_p50=p50,
                    usd_p90=p90,
                    formula=(
                        f"I(award_date ~ U[{expected_award_date.isoformat()}, {award_date_latest.isoformat()}] "
                        f"> expiry {expiry_dt.isoformat()}) × base × U[{req_lo*100:.1f}%, {req_hi*100:.1f}%] "
                        f"(P_expired={p_exp*100:.0f}%)"
                    ),
                    inputs=val_inputs,
                    unpriced=False,
                    note=f"Quote expires {expiry_dt.isoformat()}; {p_exp*100:.0f}% chance award occurs after expiry.",
                ),
                samples,
            )

    # 3. liquidated_damages
    ld = clauses_by_type.get("liquidated_damages")
    if ld is None or ld.status == "silent":
        unpriced_risks.append("liquidated_damages: silent (no delay remedy stated)")
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:liquidated_damages",
                type="liquidated_damages",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Silent critical clause — unpriced risk ($0 assumed; confirm LD rate and cap).",
                inputs=[],
                unpriced=True,
                note="Document is silent on liquidated damages for late delivery.",
            )
        )
    else:
        src = _first_source(ld)
        excluded = bool(ld.params.get("excluded") is True)
        rate_wk = ld.params.get("rate_per_week_pct")
        cap_ld = ld.params.get("cap_pct")

        ld_inputs: list[Input] = [
            Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
            Input(name="need_on_site_date", value=need_on_site_date.isoformat(), origin="assumption"),
            Input(name="delay_cost_per_week", value=delay_cost_per_week, origin="assumption"),
            Input(name="transit_weeks", value=TRANSIT_WEEKS, origin="assumption"),
            Input(name="reference_ld_term", value="0.5%/wk capped at 10%", origin="assumption"),
        ]
        if lead_time is not None:
            ld_inputs.append(Input(name="lead_time_weeks_p10_p50_p90", value=[lt_p10, lt_p50, lt_p90], origin="forecast"))

        if not excluded and rate_wk is None:
            unpriced_risks.append("liquidated_damages: ambiguous (rate per week not verified)")
            ld_inputs.append(Input(name="status", value=ld.status, origin="document", source=src))
            _record(
                ClauseExposure(
                    clause_id=ld.clause_id,
                    type="liquidated_damages",
                    usd_p10=0.0,
                    usd_p50=0.0,
                    usd_p90=0.0,
                    formula="Ambiguous LD term without verified weekly rate — unpriced risk ($0 assumed).",
                    inputs=ld_inputs,
                    unpriced=True,
                    note=ld.note or "LD clause lacks a verifiable weekly rate.",
                )
            )
        else:
            if excluded:
                ld_inputs.append(Input(name="ld_excluded", value=True, origin="document", source=src))
                act_rate = 0.0
                act_cap = 0.0
            else:
                act_rate = _pct_to_frac(float(rate_wk))
                ld_inputs.append(Input(name="rate_per_week_pct", value=f"{float(rate_wk):g}%", origin="document", source=src))
                if cap_ld is not None:
                    act_cap = _pct_to_frac(float(cap_ld))
                    ld_inputs.append(Input(name="cap_pct", value=f"{float(cap_ld):g}%", origin="document", source=src))
                else:
                    act_cap = 1.0  # uncapped LDs bounded by contract value / buyer loss
                    ld_inputs.append(Input(name="cap_pct", value="uncapped", origin="document", source=src))

            samples = []
            for i in range(n_samples):
                deliv_dt = expected_award_date + timedelta(days=ship_days_from_award[i] + TRANSIT_WEEKS * 7.0)
                slip_w = max(0.0, (deliv_dt - need_on_site_date).days / 7.0)
                buyer_loss = slip_w * delay_cost_per_week
                rec_ref = min(buyer_loss, REF_LD_RATE_PER_WEEK * slip_w * base, REF_LD_CAP_PCT * base)
                if excluded:
                    rec_act = 0.0
                else:
                    rec_act = min(buyer_loss, act_rate * slip_w * base, act_cap * base)
                samples.append(max(0.0, rec_ref - rec_act))

            p10, p50, p90 = _p10_p50_p90(samples)
            act_desc = "excluded (recovery=$0)" if excluded else f"{act_rate*100:.2f}%/wk cap {act_cap*100:.1f}%"
            _record(
                ClauseExposure(
                    clause_id=ld.clause_id,
                    type="liquidated_damages",
                    usd_p10=p10,
                    usd_p50=p50,
                    usd_p90=p90,
                    formula=(
                        "max(0, recovery_ref − recovery_actual) where slip = max(0, ship + 2w transit − need_on_site), "
                        f"reference = 0.5%/wk capped at 10%, actual = {act_desc}; isolates exposure from weak LD terms"
                    ),
                    inputs=ld_inputs,
                    unpriced=False,
                    note=("LDs excluded: buyer bears full shortfall vs 0.5%/wk (10% cap) reference." if excluded else f"LD shortfall vs 0.5%/wk (10% cap) reference."),
                ),
                samples,
            )

    # 4. warranty
    war = clauses_by_type.get("warranty")
    if war is None or war.status == "silent":
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:warranty",
                type="warranty",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Silent on warranty — $0 priced.",
                inputs=[],
                unpriced=False,
                note="Document does not state warranty terms.",
            )
        )
    else:
        src = _first_source(war)
        starts = str(war.params.get("starts") or "").lower()
        months = war.params.get("months")
        alt_ship_m = war.params.get("alt_months_from_shipment")
        w_val_yr = float(assumptions.get("warranty_value_pct_per_year", 0.015))

        w_inputs: list[Input] = [
            Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
            Input(name="warranty_starts", value=war.params.get("starts") or "unspecified", origin="document", source=src),
            Input(name="energization_date", value=energization_date.isoformat(), origin="assumption"),
            Input(name="warranty_value_pct_per_year", value=w_val_yr, origin="assumption"),
        ]
        if months is not None:
            w_inputs.append(Input(name="warranty_months", value=int(months), origin="document", source=src))
        if alt_ship_m is not None:
            w_inputs.append(Input(name="alt_months_from_shipment", value=int(alt_ship_m), origin="document", source=src))
        if lead_time is not None:
            w_inputs.append(Input(name="lead_time_weeks_p10_p50_p90", value=[lt_p10, lt_p50, lt_p90], origin="forecast"))

        samples = []
        starts_at_ship = any(tok in starts for tok in ("ship", "factory", "exw", "fob"))
        starts_at_deliv = "deliver" in starts
        starts_at_energ = any(tok in starts for tok in ("energ", "commiss", "start", "substantial", "accept"))

        for i in range(n_samples):
            ship_dt = expected_award_date + timedelta(days=ship_days_from_award[i])
            if starts_at_ship and not starts_at_energ:
                m_lost = max(0.0, (energization_date - ship_dt).days / 30.4375)
                if months is not None:
                    m_lost = min(m_lost, float(months))
            elif starts_at_deliv and not starts_at_energ:
                deliv_dt = ship_dt + timedelta(days=TRANSIT_WEEKS * 7.0)
                m_lost = max(0.0, (energization_date - deliv_dt).days / 30.4375)
                if months is not None:
                    m_lost = min(m_lost, float(months))
            elif starts_at_energ and alt_ship_m is not None and months is not None:
                # "X months from energization or Y months from shipment, whichever first"
                ship_to_energ_m = max(0.0, (energization_date - ship_dt).days / 30.4375)
                m_lost = max(0.0, float(months) + ship_to_energ_m - float(alt_ship_m))
                m_lost = min(m_lost, float(months))
            else:
                m_lost = 0.0
            samples.append(base * w_val_yr * (m_lost / 12.0))

        p10, p50, p90 = _p10_p50_p90(samples)
        _record(
            ClauseExposure(
                clause_id=war.clause_id,
                type="warranty",
                usd_p10=p10,
                usd_p50=p50,
                usd_p90=p90,
                formula=f"base × warranty_value_pct_per_year ({w_val_yr*100:.2f}%/yr) × months_lost_before_energization / 12",
                inputs=w_inputs,
                unpriced=False,
                note=(
                    "Warranty clock starts before energization, eroding in-service coverage."
                    if p50 > 0 or p90 > 0
                    else "Warranty aligns with energization; no pre-energization coverage erosion."
                ),
            ),
            samples,
        )

    # 5. delivery_terms
    deliv = clauses_by_type.get("delivery_terms")
    if deliv is not None and deliv.status != "silent" and _is_freight_excluded(deliv):
        src = _first_source(deliv)
        fr_lo, fr_hi = [float(x) for x in assumptions.get("freight_pct_if_excluded", [0.015, 0.035])]
        samples = [base * rng.uniform(fr_lo, fr_hi) for _ in range(n_samples)]
        p10, p50, p90 = _p10_p50_p90(samples)
        _record(
            ClauseExposure(
                clause_id=deliv.clause_id,
                type="delivery_terms",
                usd_p10=p10,
                usd_p50=p50,
                usd_p90=p90,
                formula=f"base × U[{fr_lo*100:.2f}%, {fr_hi*100:.2f}%] (freight excluded / FOB origin)",
                inputs=[
                    Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
                    Input(
                        name="delivery_terms",
                        value=deliv.params.get("incoterm_or_fob") or "freight_excluded",
                        origin="document",
                        source=src,
                    ),
                    Input(name="freight_pct_if_excluded", value=[fr_lo, fr_hi], origin="assumption"),
                ],
                unpriced=False,
                note="Buyer pays freight under FOB origin / freight-excluded terms.",
            ),
            samples,
        )
    else:
        src = _first_source(deliv)
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:delivery_terms",
                type="delivery_terms",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Freight included or delivery terms silent — $0 freight adder.",
                inputs=([Input(name="delivery_terms", value=deliv.params, origin="document", source=src)] if deliv and deliv.status != "silent" else []),
                unpriced=False,
                note=("Freight included in base price." if deliv and deliv.status == "present" else "Delivery terms silent."),
            )
        )

    # 6. storage
    stor = clauses_by_type.get("storage")
    if stor is not None and stor.status != "silent" and (
        stor.params.get("fee_per_month") is not None or stor.params.get("fee_pct_per_month") is not None
    ):
        src = _first_source(stor)
        p_snr = float(assumptions.get("site_not_ready_probability", 0.3))
        m_lo, m_hi = [float(x) for x in assumptions.get("site_not_ready_months", [1, 4])]
        free_days = int(stor.params.get("free_days") or 0)
        free_months = free_days / 30.0

        st_inputs: list[Input] = [
            Input(name="site_not_ready_probability", value=p_snr, origin="assumption"),
            Input(name="site_not_ready_months", value=[m_lo, m_hi], origin="assumption"),
            Input(name="free_days", value=free_days, origin="document" if stor.params.get("free_days") is not None else "assumption", source=src if stor.params.get("free_days") is not None else None),
        ]
        if stor.params.get("fee_per_month") is not None:
            monthly_fee = float(stor.params["fee_per_month"])
            st_inputs.append(Input(name="fee_per_month", value=monthly_fee, origin="document", source=src))
            fee_desc = f"${monthly_fee:,.0f}/mo"
        else:
            raw_fee_pct = float(stor.params["fee_pct_per_month"])
            fee_pct = _pct_to_frac(raw_fee_pct)
            monthly_fee = fee_pct * base
            st_inputs.append(Input(name="fee_pct_per_month", value=f"{raw_fee_pct:g}%", origin="document", source=src))
            st_inputs.append(Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)))
            fee_desc = f"{raw_fee_pct:g}%/mo × base"

        samples = []
        for _ in range(n_samples):
            if rng.random() < p_snr:
                billable_m = max(0.0, rng.uniform(m_lo, m_hi) - free_months)
                samples.append(billable_m * monthly_fee)
            else:
                samples.append(0.0)
        p10, p50, p90 = _p10_p50_p90(samples)
        _record(
            ClauseExposure(
                clause_id=stor.clause_id,
                type="storage",
                usd_p10=p10,
                usd_p50=p50,
                usd_p90=p90,
                formula=f"Bernoulli(p={p_snr:.2f}) × max(0, U[{m_lo:g}, {m_hi:g}] mo − {free_days}d/30) × {fee_desc}",
                inputs=st_inputs,
                unpriced=False,
                note=f"Storage fees apply after {free_days} free days if site is not ready.",
            ),
            samples,
        )
    else:
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:storage",
                type="storage",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="No quantified storage fee — $0 priced.",
                inputs=[],
                unpriced=False,
                note="Storage fee not specified or silent.",
            )
        )

    # 7. payment_terms
    pay = clauses_by_type.get("payment_terms")
    if pay is not None and pay.status != "silent" and pay.params.get("deposit_pct") is not None and float(pay.params["deposit_pct"]) > 0:
        src = _first_source(pay)
        raw_dep_pct = float(pay.params["deposit_pct"])
        dep_pct = _pct_to_frac(raw_dep_pct)
        coc = float(assumptions.get("cost_of_capital_annual", 0.09))
        samples = [
            dep_pct * base * coc * (ship_days_from_award[i] / 365.25)
            for i in range(n_samples)
        ]
        p10, p50, p90 = _p10_p50_p90(samples)
        pay_inputs = [
            Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
            Input(name="deposit_pct", value=f"{raw_dep_pct:g}%", origin="document", source=src),
            Input(name="cost_of_capital_annual", value=coc, origin="assumption"),
        ]
        if lead_time is not None:
            pay_inputs.append(Input(name="lead_time_weeks_p10_p50_p90", value=[lt_p10, lt_p50, lt_p90], origin="forecast"))
        _record(
            ClauseExposure(
                clause_id=pay.clause_id,
                type="payment_terms",
                usd_p10=p10,
                usd_p50=p50,
                usd_p90=p90,
                formula=f"deposit_pct ({raw_dep_pct:g}%) × base × cost_of_capital ({coc*100:.1f}%/yr) × (months_award_to_ship / 12)",
                inputs=pay_inputs,
                unpriced=False,
                note=f"Financing cost of {raw_dep_pct:g}% upfront deposit held until shipment.",
            ),
            samples,
        )
    else:
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:payment_terms",
                type="payment_terms",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="No upfront deposit stated — $0 financing cost.",
                inputs=[],
                unpriced=False,
                note="No upfront deposit or payment terms silent.",
            )
        )

    # 8. cancellation
    canc = clauses_by_type.get("cancellation")
    if canc is not None and canc.status != "silent" and canc.params.get("fee_pct") is not None:
        src = _first_source(canc)
        p_canc = float(assumptions.get("cancel_probability", 0.03))
        raw_fee_pct = float(canc.params["fee_pct"])
        fee_pct = _pct_to_frac(raw_fee_pct)
        expected_val = p_canc * fee_pct * base
        samples = [expected_val] * n_samples
        p10, p50, p90 = _p10_p50_p90(samples)
        _record(
            ClauseExposure(
                clause_id=canc.clause_id,
                type="cancellation",
                usd_p10=p10,
                usd_p50=p50,
                usd_p90=p90,
                formula=f"cancel_probability ({p_canc*100:.1f}%) × fee_pct ({raw_fee_pct:g}%) × base (expected cost)",
                inputs=[
                    Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
                    Input(name="fee_pct", value=f"{raw_fee_pct:g}%", origin="document", source=src),
                    Input(name="cancel_probability", value=p_canc, origin="assumption"),
                ],
                unpriced=False,
                note=f"Expected cancellation fee exposure at {p_canc*100:.1f}% cancellation probability.",
            ),
            samples,
        )
    else:
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:cancellation",
                type="cancellation",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="No fixed cancellation fee percentage stated — $0 priced.",
                inputs=[],
                unpriced=False,
                note="Cancellation fee not quantified or silent.",
            )
        )

    # 9. change_order_rates
    co = clauses_by_type.get("change_order_rates")
    if co is not None and co.status != "silent" and co.params.get("labor_rate_per_hour") is not None:
        src = _first_source(co)
        rate = float(co.params["labor_rate_per_hour"])
        h_lo, h_hi = [float(x) for x in assumptions.get("change_order_hours_expected", [120, 400])]
        co_inputs = [
            Input(name="labor_rate_per_hour", value=rate, origin="document", source=src),
            Input(name="change_order_hours_expected", value=[h_lo, h_hi], origin="assumption"),
        ]
        if median_labor_rate is None:
            _record(
                ClauseExposure(
                    clause_id=co.clause_id,
                    type="change_order_rates",
                    usd_p10=0.0,
                    usd_p50=0.0,
                    usd_p90=0.0,
                    formula="Single-bid mode: hours × max(0, rate − peer_median_rate) = $0 (no peer bids to compute median).",
                    inputs=co_inputs,
                    unpriced=False,
                    note=f"Quoted change-order labor rate is ${rate:,.0f}/hr; requires peer bids for median comparison.",
                )
            )
        else:
            co_inputs.append(Input(name="peer_median_labor_rate", value=round(median_labor_rate, 2), origin="document"))
            diff = max(0.0, rate - median_labor_rate)
            samples = [rng.uniform(h_lo, h_hi) * diff for _ in range(n_samples)]
            p10, p50, p90 = _p10_p50_p90(samples)
            _record(
                ClauseExposure(
                    clause_id=co.clause_id,
                    type="change_order_rates",
                    usd_p10=p10,
                    usd_p50=p50,
                    usd_p90=p90,
                    formula=f"U[{h_lo:g}, {h_hi:g}] hrs × max(0, ${rate:,.0f}/hr − peer median ${median_labor_rate:,.0f}/hr)",
                    inputs=co_inputs,
                    unpriced=False,
                    note=(
                        f"Labor rate is ${diff:,.0f}/hr above peer median."
                        if diff > 0
                        else f"Labor rate (${rate:,.0f}/hr) is at or below peer median (${median_labor_rate:,.0f}/hr)."
                    ),
                ),
                samples,
            )
    else:
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:change_order_rates",
                type="change_order_rates",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="No change-order labor rate stated — $0 differential.",
                inputs=[],
                unpriced=False,
                note="Change-order labor rate silent or unquantified.",
            )
        )

    # 10. tariff_passthrough
    tar = clauses_by_type.get("tariff_passthrough")
    if tar is not None and tar.status != "silent" and tar.params.get("applies") is True:
        src = _first_source(tar)
        p_t = float(assumptions.get("tariff_change_probability", 0.25))
        t_lo, t_hi = [float(x) for x in assumptions.get("tariff_change_pct", [0.05, 0.15])]
        imp_share = float(assumptions.get("imported_share", 0.4))
        samples = [
            (base * imp_share * rng.uniform(t_lo, t_hi)) if rng.random() < p_t else 0.0
            for _ in range(n_samples)
        ]
        p10, p50, p90 = _p10_p50_p90(samples)
        _record(
            ClauseExposure(
                clause_id=tar.clause_id,
                type="tariff_passthrough",
                usd_p10=p10,
                usd_p50=p50,
                usd_p90=p90,
                formula=(
                    f"Bernoulli(p={p_t:.2f}) × U[{t_lo*100:.1f}%, {t_hi*100:.1f}%] "
                    f"× imported_share ({imp_share*100:.0f}%) × base"
                ),
                inputs=[
                    Input(name="base_price", value=base, origin="document", source=_first_source(bp_clause)),
                    Input(name="tariff_passthrough_applies", value=True, origin="document", source=src),
                    Input(name="tariff_change_probability", value=p_t, origin="assumption"),
                    Input(name="tariff_change_pct", value=[t_lo, t_hi], origin="assumption"),
                    Input(name="imported_share", value=imp_share, origin="assumption"),
                ],
                unpriced=False,
                note="New or increased tariffs/duties passed through to buyer.",
            ),
            samples,
        )
    else:
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:tariff_passthrough",
                type="tariff_passthrough",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="No tariff passthrough clause — $0 tariff exposure.",
                inputs=[],
                unpriced=False,
                note="Tariffs included or clause silent.",
            )
        )

    # 11. startup_commissioning
    sc = clauses_by_type.get("startup_commissioning")
    if sc is not None and sc.status != "silent" and sc.params.get("included") is False:
        src = _first_source(sc)
        if sc.params.get("rate_per_day") is not None:
            rate_day = float(sc.params["rate_per_day"])
            d_lo, d_hi = [float(x) for x in assumptions.get("commissioning_days", [5, 10])]
            samples = [rng.uniform(d_lo, d_hi) * rate_day for _ in range(n_samples)]
            p10, p50, p90 = _p10_p50_p90(samples)
            _record(
                ClauseExposure(
                    clause_id=sc.clause_id,
                    type="startup_commissioning",
                    usd_p10=p10,
                    usd_p50=p50,
                    usd_p90=p90,
                    formula=f"U[{d_lo:g}, {d_hi:g}] commissioning days × ${rate_day:,.0f}/day",
                    inputs=[
                        Input(name="startup_commissioning_included", value=False, origin="document", source=src),
                        Input(name="rate_per_day", value=rate_day, origin="document", source=src),
                        Input(name="commissioning_days", value=[d_lo, d_hi], origin="assumption"),
                    ],
                    unpriced=False,
                    note=f"Startup/commissioning excluded; priced at ${rate_day:,.0f}/day for {d_lo:g}–{d_hi:g} days.",
                ),
                samples,
            )
        else:
            unpriced_risks.append("startup_commissioning: excluded with no daily field-service rate quoted")
            _record(
                ClauseExposure(
                    clause_id=sc.clause_id,
                    type="startup_commissioning",
                    usd_p10=0.0,
                    usd_p50=0.0,
                    usd_p90=0.0,
                    formula="Startup/commissioning excluded with no quoted daily rate — unpriced risk ($0 assumed).",
                    inputs=[Input(name="startup_commissioning_included", value=False, origin="document", source=src)],
                    unpriced=True,
                    note="Startup and commissioning excluded; daily rate not stated in quote.",
                )
            )
    else:
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:startup_commissioning",
                type="startup_commissioning",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Startup/commissioning included or silent — $0 adder.",
                inputs=[],
                unpriced=False,
                note=("Startup and commissioning included." if sc and sc.status == "present" else "Startup/commissioning silent."),
            )
        )

    # 12. lead_time (schedule driver feeding escalation, LD, warranty, payment)
    lt_clause = clauses_by_type.get("lead_time")
    if lt_clause is None or lt_clause.status == "silent":
        unpriced_risks.append("lead_time: silent (used equipment-class historical distribution)")
        _record(
            ClauseExposure(
                clause_id=f"{bid_terms.bid_id}:lead_time",
                type="lead_time",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Silent critical clause — unpriced schedule uncertainty (fed class distribution into escalation/LD/warranty).",
                inputs=([Input(name="lead_time_weeks_p10_p50_p90", value=[lt_p10, lt_p50, lt_p90], origin="forecast")] if lead_time else []),
                unpriced=True,
                note="Document does not state delivery lead time.",
            )
        )
    else:
        src = _first_source(lt_clause)
        lt_inputs = [
            Input(name="quoted_lead_time", value=lt_clause.params, origin="document", source=src),
        ]
        if lead_time is not None:
            lt_inputs.append(Input(name="forecast_p10_p50_p90_weeks", value=[lt_p10, lt_p50, lt_p90], origin="forecast"))
        _record(
            ClauseExposure(
                clause_id=lt_clause.clause_id,
                type="lead_time",
                usd_p10=0.0,
                usd_p50=0.0,
                usd_p90=0.0,
                formula="Schedule risk priced indirectly via escalation, liquidated_damages, warranty, and payment_terms.",
                inputs=lt_inputs,
                unpriced=False,
                note=f"Forecast lead time: {lt_p10:.1f}–{lt_p90:.1f} wks (P50 {lt_p50:.1f} wks).",
            )
        )

    total_p10, total_p50, total_p90 = _p10_p50_p90(total_samples)
    adj_p10 = round(base + total_p10, 2)
    adj_p50 = round(base + total_p50, 2)
    adj_p90 = round(base + total_p90, 2)

    return BidExposure(
        bid_id=bid_terms.bid_id,
        base_price=base_price,
        items=items,
        total_p10=total_p10,
        total_p50=total_p50,
        total_p90=total_p90,
        adjusted_p10=adj_p10,
        adjusted_p50=adj_p50,
        adjusted_p90=adj_p90,
        lead_time=lead_time,
        unpriced_risks=unpriced_risks,
    )
