"""Lead-time forecasting via split-conformal actual/quoted ratio model (with class prior fallback)."""

from __future__ import annotations

import csv
import math
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from fineprint.llm import repo_root
from fineprint.schema import LeadTimeForecast

# Wide fallback priors when data/lead_time_history.csv is missing or lacks rows for a class:
# (p10_ratio, p50_ratio, p90_ratio), (p10_weeks, p50_weeks, p90_weeks)
_CLASS_PRIORS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
    "switchgear": ((1.05, 1.25, 1.50), (34.0, 48.0, 64.0)),
    "chiller": ((1.02, 1.18, 1.40), (28.0, 40.0, 56.0)),
    "generator": ((1.05, 1.22, 1.45), (36.0, 52.0, 70.0)),
    "transformer": ((1.08, 1.30, 1.60), (40.0, 58.0, 80.0)),
    "ups": ((1.00, 1.15, 1.35), (20.0, 30.0, 44.0)),
}
_DEFAULT_PRIOR = ((1.00, 1.20, 1.45), (26.0, 40.0, 58.0))

# Drawing-approval adder when quote basis is "after approved drawings" (4-8 weeks)
DRAWING_APPROVAL_WEEKS = (4.0, 6.0, 8.0)


def _quantile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolated empirical quantile on a non-empty sorted list."""
    n = len(sorted_vals)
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


def _parse_date(val: date | str | None) -> date:
    if isinstance(val, date):
        return val
    if isinstance(val, str) and val.strip():
        return date.fromisoformat(val.strip()[:10])
    return date.today()


def _normalize_quoted(quoted_weeks: list[int] | tuple[int, int] | int | None) -> list[int] | None:
    if quoted_weeks is None:
        return None
    if isinstance(quoted_weeks, (int, float)):
        w = int(round(quoted_weeks))
        return [w, w]
    vals = [int(round(x)) for x in quoted_weeks if x is not None]
    if not vals:
        return None
    if len(vals) == 1:
        return [vals[0], vals[0]]
    return [min(vals), max(vals)]


def _is_after_drawings(basis: str | None) -> bool:
    if not basis:
        return False
    b = basis.lower()
    return any(tok in b for tok in ("drawing", "submittal", "approval", "approved"))


def forecast_lead_time(
    equipment_class: str,
    quoted_weeks: list[int] | tuple[int, int] | int | None = None,
    award_date: date | str | None = None,
    history_csv: str | Path | None = None,
    *,
    vendor_tier: str | None = None,
    basis: str | None = None,
) -> LeadTimeForecast:
    """Forecast P10/P50/P90 lead time (weeks) and ship dates for an equipment order."""
    eq_class = (equipment_class or "switchgear").strip().lower()
    q_norm = _normalize_quoted(quoted_weeks)
    award_dt = _parse_date(award_date)
    csv_path = Path(history_csv) if history_csv is not None else (repo_root() / "data" / "lead_time_history.csv")

    rows: list[dict[str, str]] = []
    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                if (row.get("equipment_class") or "").strip().lower() == eq_class:
                    rows.append(row)

    drivers: list[str] = []
    sources: list[str] = []
    coverage_heldout: float | None = None

    # Parse valid numeric records
    parsed: list[tuple[date, float, float, str]] = []
    for row in rows:
        try:
            q_w = float(row["quoted_weeks"])
            a_w = float(row["actual_weeks"])
            o_dt = date.fromisoformat(row["order_date"].strip()[:10])
            tier = (row.get("vendor_tier") or "").strip()
            if q_w > 0 and a_w > 0:
                parsed.append((o_dt, q_w, a_w, tier))
        except (KeyError, ValueError):
            continue

    parsed.sort(key=lambda x: x[0])
    n_history = len(parsed)

    if n_history >= 6:
        sources.append(f"{csv_path.name} ({n_history} historical {eq_class} orders)")
        split_idx = max(3, int(round(n_history * 0.70)))
        if split_idx >= n_history - 1:
            split_idx = n_history - 2
        train = parsed[:split_idx]
        cal = parsed[split_idx:]

        train_ratios = sorted(a / q for _, q, a, _ in train)
        cal_ratios = sorted(a / q for _, q, a, _ in cal)

        tr_q10 = _quantile(train_ratios, 0.10)
        tr_q90 = _quantile(train_ratios, 0.90)

        # Empirical coverage of train-fitted P10-P90 band on held-out newer 30%
        in_band = sum(1 for _, q, a, _ in cal if (q * tr_q10) <= a <= (q * tr_q90))
        coverage_heldout = round(in_band / len(cal), 3) if cal else None

        # Split-conformal calibrated quantiles on calibration split (finite-sample adjusted)
        n_cal = len(cal_ratios)
        alpha_lo = max(0.0, 0.10 * (1.0 - 1.0 / (n_cal + 1)))
        alpha_hi = min(1.0, 0.90 * (1.0 + 1.0 / (n_cal + 1)))
        r_p10 = _quantile(cal_ratios, alpha_lo)
        r_p50 = _quantile(cal_ratios, 0.50)
        r_p90 = _quantile(cal_ratios, alpha_hi)

        # Optional vendor-tier effect analysis
        tier_ratios: dict[str, list[float]] = {}
        for _, q, a, tier in parsed:
            if tier:
                tier_ratios.setdefault(tier, []).append(a / q)

        tier_mult = 1.0
        if len(tier_ratios) >= 2:
            tier_meds = {t: median(vs) for t, vs in tier_ratios.items() if len(vs) >= 2}
            if tier_meds:
                summary_parts = [f"{t}: {m:.2f}x" for t, m in sorted(tier_meds.items())]
                drivers.append(f"Vendor-tier median actual/quoted ratios: {', '.join(summary_parts)}.")
                if vendor_tier and vendor_tier in tier_meds:
                    overall_med = median([a / q for _, q, a, _ in parsed])
                    if overall_med > 0:
                        tier_mult = tier_meds[vendor_tier] / overall_med
                        drivers.append(
                            f"Applied vendor tier '{vendor_tier}' adjustment ({tier_mult:.2f}x relative to class median)."
                        )

        all_ratios_med = median([a / q for _, q, a, _ in parsed])
        drivers.insert(
            0,
            f"Historical {eq_class} median slip: {all_ratios_med:.2f}x quoted ({(all_ratios_med - 1.0) * 100:+.0f}%) across {n_history} orders.",
        )
        if coverage_heldout is not None:
            drivers.append(
                f"Split-conformal calibration: fit on older {len(train)} orders, calibrated on newer {len(cal)} orders "
                f"(held-out P10–P90 empirical coverage: {coverage_heldout * 100:.0f}%)."
            )

        if q_norm is not None:
            quoted_mid = (q_norm[0] + q_norm[1]) / 2.0
            p10 = quoted_mid * r_p10 * tier_mult
            p50 = quoted_mid * r_p50 * tier_mult
            p90 = quoted_mid * r_p90 * tier_mult
            method = "split_conformal_ratio"
        else:
            actuals = sorted(a for _, _, a, _ in parsed)
            p10 = _quantile(actuals, 0.10)
            p50 = _quantile(actuals, 0.50)
            p90 = _quantile(actuals, 0.90)
            method = "empirical_class_distribution"
            drivers.append("No quoted lead time provided; used historical actual lead-time distribution for class.")
    else:
        prior_ratios, prior_weeks = _CLASS_PRIORS.get(eq_class, _DEFAULT_PRIOR)
        method = "class_prior_fallback"
        sources.append("fallback: wide equipment-class prior (lead_time_history.csv unavailable or insufficient rows)")
        drivers.append(
            f"FALLBACK PRIOR: lead_time_history.csv absent or <6 rows for '{eq_class}'; "
            f"using wide class prior ratios ({prior_ratios[0]:.2f}x / {prior_ratios[1]:.2f}x / {prior_ratios[2]:.2f}x)."
        )
        if q_norm is not None:
            quoted_mid = (q_norm[0] + q_norm[1]) / 2.0
            p10 = quoted_mid * prior_ratios[0]
            p50 = quoted_mid * prior_ratios[1]
            p90 = quoted_mid * prior_ratios[2]
        else:
            p10, p50, p90 = prior_weeks
            drivers.append("No quoted lead time provided; using wide class prior week bounds.")

    # Add drawing-approval cycle if quote lead time starts after approved drawings
    if _is_after_drawings(basis):
        p10 += DRAWING_APPROVAL_WEEKS[0]
        p50 += DRAWING_APPROVAL_WEEKS[1]
        p90 += DRAWING_APPROVAL_WEEKS[2]
        drivers.append(
            "Quote basis is 'after approved drawings': added 4–8 weeks (P10 +4w, P50 +6w, P90 +8w) for submittal approval."
        )

    # Ensure monotonic ordering
    p10 = round(max(1.0, p10), 1)
    p50 = round(max(p10, p50), 1)
    p90 = round(max(p50, p90), 1)

    return LeadTimeForecast(
        equipment_class=eq_class,
        quoted_weeks=q_norm,
        p10_weeks=p10,
        p50_weeks=p50,
        p90_weeks=p90,
        ship_date_p10=award_dt + timedelta(days=round(p10 * 7)),
        ship_date_p50=award_dt + timedelta(days=round(p50 * 7)),
        ship_date_p90=award_dt + timedelta(days=round(p90 * 7)),
        method=method,
        coverage_heldout=coverage_heldout,
        n_history=n_history,
        drivers=drivers,
        sources=sources,
    )
