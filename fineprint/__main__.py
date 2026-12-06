"""CLI entrypoint: python -m fineprint review <pkg_dir> [--out out/] [--offline]."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fineprint.pipeline import review_package
from fineprint.schema import PackageReview


def _fmt_usd(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"${val:,.0f}"


def _print_summary(review: PackageReview, out_dir: Path) -> None:
    lvl = review.level
    bids_by_id = {b.bid_id: b for b in review.bids}
    exps_by_id = {e.bid_id: e for e in review.exposures}

    print(f"=== Fine Print Review: {review.package_id} ({review.context.get('project', '')}) ===")
    verdict = lvl.recommendation.upper()
    if lvl.recommended_bid:
        v_name = bids_by_id[lvl.recommended_bid].vendor or lvl.recommended_bid
        print(f"Verdict: {verdict} -> {lvl.recommended_bid} ({v_name})")
    else:
        print(f"Verdict: {verdict}")

    if lvl.flipped and lvl.paper_lowest_bid and lvl.ranking:
        print(
            f"Ranking Flipped: paper-lowest was {lvl.paper_lowest_bid}, "
            f"risk-adjusted #1 is {lvl.ranking[0].bid_id}"
        )

    for r in lvl.reasons:
        print(f"  - {r}")

    print()
    print(f"{'Rank':<5} {'Bid ID':<32} {'Base':>12} {'Adj P10':>12} {'Adj P50':>12} {'Adj P90':>12} {'Unpriced':>8}")
    print("-" * 98)
    for row in lvl.ranking:
        exp = exps_by_id.get(row.bid_id)
        unp = len(exp.unpriced_risks) if exp else 0
        print(
            f"#{row.rank:<4} {row.bid_id:<32} "
            f"{_fmt_usd(row.base_price):>12} "
            f"{_fmt_usd(row.adjusted_p10):>12} "
            f"{_fmt_usd(row.adjusted_p50):>12} "
            f"{_fmt_usd(row.adjusted_p90):>12} "
            f"{unp:>8}"
        )

    print()
    if review.scope is not None:
        sc = review.scope
        n_cats = len(sc.categories)
        n_gaps = len(sc.gaps)
        priced_gaps = [g for g in sc.gaps if g.priced]
        n_priced = len(priced_gaps)
        mid_sum = sum(float(g.usd_mid or 0.0) for g in priced_gaps)
        n_unpriced = sum(1 for g in sc.gaps if not g.priced and g.overlaps_term is None)
        print(
            f"Scope: {n_cats} categories, {n_gaps} gaps "
            f"({n_priced} priced, {_fmt_usd(mid_sum)} mid), {n_unpriced} unpriced"
        )
    print(
        f"Clarifications drafted: {len(lvl.clarifications)} | "
        f"Needs human review: {len(lvl.needs_human)}"
    )
    run = review.run
    print(
        f"Run: model={run.get('model')} | model cost=${run.get('cost_usd', 0.0):.4f} | "
        f"model latency={run.get('llm_latency_s', 0.0):.1f}s | wall={run.get('latency_s', 0.0):.2f}s | "
        f"cached={run.get('bids_cached', 0)}/{run.get('bids_total', 0)}"
    )
    print(f"Written: {out_dir / 'review.json'} and {out_dir / 'report.html'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m fineprint",
        description="Fine Print: commercial-terms risk analysis and bid leveling",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    rev = sub.add_parser("review", help="Run full review on a bid package folder")
    rev.add_argument("package_dir", help="Path to package folder containing context.json and quote files")
    rev.add_argument(
        "--out",
        default=None,
        help="Output directory for review.json and report.html (default: out/<package_dir_name>)",
    )
    rev.add_argument(
        "--offline",
        action="store_true",
        help="Use cached LLM responses only (no API calls)",
    )
    rev.add_argument(
        "--model",
        default=None,
        help="Override LLM model name (default: FINEPRINT_MODEL from .env)",
    )
    rev.add_argument(
        "--history-csv",
        default=None,
        help="Optional path to lead_time_history.csv",
    )

    args = parser.parse_args(argv)
    if args.command == "review":
        pkg_path = Path(args.package_dir)
        out_dir = Path(args.out) if args.out else (Path("out") / pkg_path.name)
        review = review_package(
            pkg_path,
            out_dir=out_dir,
            offline=args.offline,
            model=args.model,
            history_csv=args.history_csv,
        )
        _print_summary(review, out_dir)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
