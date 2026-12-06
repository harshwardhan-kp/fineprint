"""End-to-end commercial review pipeline (review_package)."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, UTC
from pathlib import Path
from statistics import median
from typing import Any

from fineprint.extract import extract_terms
from fineprint.exposure import price_exposure
from fineprint.lead_time import forecast_lead_time
from fineprint.level import level_commercial
from fineprint.schema import BidExposure, BidScope, BidTerms, PackageReview
from fineprint.scope import apply_scope_gaps_to_exposures, extract_scope, level_scope

QUOTE_SUFFIXES = {".pdf", ".txt", ".md"}


def discover_quote_files(package_dir: Path) -> list[Path]:
    """Return sorted quote documents (*.pdf, *.txt, *.md) in package_dir."""
    files = [
        p
        for p in sorted(package_dir.iterdir(), key=lambda x: x.name.lower())
        if p.is_file()
        and not p.name.startswith(".")
        and p.name.lower() != "context.json"
        and p.suffix.lower() in QUOTE_SUFFIXES
    ]
    return files


def _quoted_weeks_from_bid(bid: BidTerms) -> tuple[list[int] | None, str | None]:
    for c in bid.clauses:
        if c.type == "lead_time" and c.status != "silent":
            w_min = c.params.get("weeks_min")
            w_max = c.params.get("weeks_max")
            basis = c.params.get("basis")
            vals: list[int] = []
            if w_min is not None:
                vals.append(int(round(float(w_min))))
            if w_max is not None:
                vals.append(int(round(float(w_max))))
            quoted = [min(vals), max(vals)] if vals else None
            return quoted, (str(basis) if basis else None)
    return None, None


def _compute_peer_median_labor_rate(bids: list[BidTerms]) -> float | None:
    rates: list[float] = []
    for bid in bids:
        for c in bid.clauses:
            if c.type == "change_order_rates" and c.status != "silent":
                r = c.params.get("labor_rate_per_hour")
                if r is not None:
                    rates.append(float(r))
    if len(rates) >= 2:
        return float(median(rates))
    return None


def review_package(
    package_dir: str | Path,
    out_dir: str | Path | None = None,
    *,
    offline: bool = False,
    model: str | None = None,
    history_csv: str | Path | None = None,
    cache_path: Path | None = None,
) -> PackageReview:
    """Run extract_terms -> forecast_lead_time -> price_exposure -> level_commercial on a package."""
    pkg_path = Path(package_dir)
    if not pkg_path.is_dir():
        raise FileNotFoundError(f"Package directory not found: {pkg_path}")

    context_path = pkg_path / "context.json"
    if not context_path.is_file():
        raise FileNotFoundError(f"Package context.json not found: {context_path}")

    context: dict[str, Any] = json.loads(context_path.read_text(encoding="utf-8"))
    quote_files = discover_quote_files(pkg_path)
    if not quote_files:
        raise ValueError(f"No quote documents (*.pdf, *.txt, *.md) found in {pkg_path}")

    started_at = datetime.now(UTC).isoformat()
    t0 = time.perf_counter()

    # 1. Extract commercial clauses for every bid
    # One model call per quote, run in parallel; results keep the file order.
    def _extract(qf: Path) -> BidTerms:
        return extract_terms(qf, bid_id=qf.stem, offline=offline, model=model, cache_path=cache_path)

    # 1b. Scope items for every bid. Terms and scope calls are independent, so all of them run at once.
    def _extract_scope_one(qf: Path) -> BidScope:
        return extract_scope(qf, bid_id=qf.stem, offline=offline, model=model, cache_path=cache_path)

    with ThreadPoolExecutor(max_workers=min(16, 2 * len(quote_files))) as pool:
        terms_futures = [pool.submit(_extract, qf) for qf in quote_files]
        scope_futures = [pool.submit(_extract_scope_one, qf) for qf in quote_files]
        bids: list[BidTerms] = [f.result() for f in terms_futures]
        scope_bids: list[BidScope] = [f.result() for f in scope_futures]

    scope_level = level_scope(scope_bids, bids, context)

    # 2. Forecast lead time + 3. Price commercial risk exposure per bid
    eq_class = str(context.get("equipment_class") or "switchgear")
    award_date = context.get("expected_award_date")
    peer_median_labor = _compute_peer_median_labor_rate(bids)

    exposures: list[BidExposure] = []
    for bid in bids:
        quoted_weeks, basis = _quoted_weeks_from_bid(bid)
        lt = forecast_lead_time(
            equipment_class=eq_class,
            quoted_weeks=quoted_weeks,
            award_date=award_date,
            history_csv=history_csv,
            basis=basis,
        )
        exp = price_exposure(
            bid,
            context,
            lt,
            median_labor_rate=peer_median_labor,
        )
        exposures.append(exp)

    # 3b. Fold priced & unpriced scope gaps into BidExposure before commercial leveling
    exposures = apply_scope_gaps_to_exposures(exposures, scope_level, scope_bids)

    # 4. Level bids & produce recommendation + clarifications
    level = level_commercial(exposures, bids, context)

    wall_latency_s = round(time.perf_counter() - t0, 3)
    finished_at = datetime.now(UTC).isoformat()

    terms_cost_usd = round(sum(b.cost_usd for b in bids), 6)
    scope_cost_usd = round(sum(sb.cost_usd for sb in scope_bids), 6)
    total_cost_usd = round(terms_cost_usd + scope_cost_usd, 6)
    terms_llm_latency_s = round(sum(b.latency_s for b in bids), 3)
    scope_llm_latency_s = round(sum(sb.latency_s for sb in scope_bids), 3)
    llm_latency_s = round(terms_llm_latency_s + scope_llm_latency_s, 3)
    used_model = bids[0].model if bids else (model or "")
    cached_count = sum(1 for b in bids if b.cached)
    scope_cached_count = sum(1 for sb in scope_bids if sb.cached)

    review = PackageReview(
        package_id=str(context.get("package_id") or pkg_path.name),
        context=context,
        bids=bids,
        exposures=exposures,
        level=level,
        scope=scope_level,
        scope_bids=scope_bids,
        run={
            "model": used_model,
            "cost_usd": total_cost_usd,
            "terms_cost_usd": terms_cost_usd,
            "scope_cost_usd": scope_cost_usd,
            "latency_s": wall_latency_s,
            "llm_latency_s": llm_latency_s,
            "scope_llm_latency_s": scope_llm_latency_s,
            "started_at": started_at,
            "finished_at": finished_at,
            "bids_total": len(bids),
            "bids_cached": cached_count,
            "scope_bids_cached": scope_cached_count,
            "offline": offline,
        },
    )

    if out_dir is not None:
        from fineprint.report import render_report

        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "review.json").write_text(
            review.model_dump_json(indent=2),
            encoding="utf-8",
        )
        (out_path / "report.html").write_text(
            render_report(review),
            encoding="utf-8",
        )

    return review
