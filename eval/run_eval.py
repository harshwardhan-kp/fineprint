#!/usr/bin/env python3
"""Evaluate Fine Print PackageReview JSON outputs against hand-labelled gold JSON files.

Usage:
    python eval/run_eval.py out/switchgear_480v/review.json eval/gold_switchgear_480v.json \
        [out/chillers_hq/review.json eval/gold_chillers_hq.json ...] [--out docs/EVAL.md]

Prints a summary table and writes a detailed Markdown report to docs/EVAL.md.
Independently re-verifies every cited source quote against the PDFs using pypdf.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any

from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSES = ("present", "silent", "ambiguous")
VALID_MATCHES = {"exact", "normalized", "fuzzy"}


# ---------------------------------------------------------------------------
# Independent PDF text extraction & quote verification (pypdf)
# ---------------------------------------------------------------------------

def _normalize_text(text: str) -> str:
    t = text.lower()
    # Unify smart quotes and dashes
    t = t.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    t = t.replace("\u2013", "-").replace("\u2014", "-").replace("\u00a0", " ")
    # Remove hyphenated line-breaks
    t = re.sub(r"-\s*\n\s*", "", t)
    # Collapse all whitespace
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _load_pdf_pages(pdf_path: Path) -> list[str]:
    reader = PdfReader(str(pdf_path))
    return [(p.extract_text() or "") for p in reader.pages]


def _quote_in_pages(quote: str, pages: list[str], preferred_page: int | None = None) -> bool:
    if not quote or not quote.strip():
        return False
    norm_q = _normalize_text(quote)
    if not norm_q:
        return False

    # Check preferred page first, then all pages
    indices = list(range(len(pages)))
    if preferred_page is not None and 1 <= preferred_page <= len(pages):
        p_idx = preferred_page - 1
        indices = [p_idx] + [i for i in indices if i != p_idx]

    # 1. Exact or normalized substring match
    for idx in indices:
        raw = pages[idx]
        if quote in raw:
            return True
        norm_p = _normalize_text(raw)
        if norm_q in norm_p:
            return True

    # 2. Sliding-window fuzzy match (>= 0.88) on normalized text
    q_len = len(norm_q)
    if q_len < 6:
        return False
    for idx in indices:
        norm_p = _normalize_text(pages[idx])
        if not norm_p:
            continue
        step = max(1, min(12, q_len // 6))
        win = q_len
        best = 0.0
        for start in range(0, max(1, len(norm_p) - win + 1), step):
            chunk = norm_p[start : start + win + 15]
            ratio = difflib.SequenceMatcher(None, norm_q, chunk).ratio()
            if ratio > best:
                best = ratio
            if best >= 0.88:
                return True
    return False


def _find_package_dir(data_dir: Path, gold: dict[str, Any], gold_path: Path) -> Path | None:
    if not data_dir.exists():
        return None
    gold_stems = set((gold.get("bids") or {}).keys())
    # 1. Match by bid file stems inside data/<pkg>
    for sub in sorted(data_dir.iterdir()):
        if not sub.is_dir():
            continue
        pdf_stems = {p.stem for p in sub.glob("*.pdf")}
        if gold_stems and gold_stems.issubset(pdf_stems):
            return sub
    # 2. Match by package_id in context.json
    pkg_id = gold.get("package_id")
    for sub in sorted(data_dir.iterdir()):
        ctx_p = sub / "context.json"
        if ctx_p.exists():
            try:
                ctx = json.loads(ctx_p.read_text(encoding="utf-8"))
                if ctx.get("package_id") == pkg_id:
                    return sub
            except Exception:
                pass
    # 3. Match by gold filename stem (e.g., gold_switchgear_480v -> switchgear_480v)
    name = gold_path.stem.removeprefix("gold_")
    cand = data_dir / name
    if cand.is_dir():
        return cand
    return None


# ---------------------------------------------------------------------------
# Parameter comparison helpers
# ---------------------------------------------------------------------------

def _norm_str(val: str) -> str:
    s = val.strip().lower()
    s = re.sub(r"[\s_\-]+", " ", s)
    return s


def _param_matches(gold_val: Any, pred_val: Any) -> bool:
    if gold_val is None:
        return pred_val is None
    if pred_val is None:
        return False
    # bool MUST be checked before int/float because isinstance(True, int) is True
    if isinstance(gold_val, bool):
        return isinstance(pred_val, bool) and (gold_val is pred_val)
    if isinstance(gold_val, (int, float)):
        if isinstance(pred_val, bool) or not isinstance(pred_val, (int, float)):
            return False
        if gold_val == 0:
            return abs(pred_val) <= 1e-6
        return abs(pred_val - gold_val) / abs(gold_val) <= 0.01
    if isinstance(gold_val, str):
        if not isinstance(pred_val, str):
            return False
        return _norm_str(gold_val) == _norm_str(pred_val)
    return gold_val == pred_val


# ---------------------------------------------------------------------------
# Core package evaluation
# ---------------------------------------------------------------------------

def evaluate_package(
    review_path: Path,
    gold_path: Path,
    data_dir: Path,
) -> dict[str, Any]:
    review = json.loads(review_path.read_text(encoding="utf-8"))
    gold = json.loads(gold_path.read_text(encoding="utf-8"))

    pkg_id = gold.get("package_id") or review.get("package_id") or gold_path.stem
    is_heldout = "chiller" in f"{pkg_id} {gold_path.name} {review_path}".lower()

    # Index predicted bids and clauses robustly
    pred_bids: dict[str, dict[str, dict[str, Any]]] = {}
    pred_bid_objs: list[dict[str, Any]] = review.get("bids") or []
    for b in pred_bid_objs:
        if not isinstance(b, dict):
            continue
        bid_id = b.get("bid_id") or (Path(b["doc_id"]).stem if b.get("doc_id") else "")
        clause_map: dict[str, dict[str, Any]] = {}
        for c in b.get("clauses") or []:
            if isinstance(c, dict) and c.get("type"):
                clause_map[c["type"]] = c
        pred_bids[bid_id] = clause_map

    # Confusion matrix: gold_status -> pred_status -> count
    confusion: dict[str, dict[str, int]] = {
        g: {p: 0 for p in STATUSES} for g in STATUSES
    }
    status_total = 0
    status_correct = 0

    present_tp = 0
    present_fp = 0
    present_fn = 0

    param_total = 0
    param_correct = 0
    param_mismatches: list[str] = []

    page_total = 0
    page_correct = 0

    # Score clauses
    gold_bids: dict[str, dict[str, Any]] = gold.get("bids") or {}
    for bid_id, gold_clauses in gold_bids.items():
        p_clauses = pred_bids.get(bid_id, {})
        for ctype, g_info in gold_clauses.items():
            g_status = g_info.get("status", "silent")
            p_clause = p_clauses.get(ctype) or {}
            p_status = p_clause.get("status", "silent")
            if p_status not in STATUSES:
                p_status = "silent"

            status_total += 1
            if g_status in confusion:
                confusion[g_status][p_status] += 1
            if g_status == p_status:
                status_correct += 1

            # Present detection P/R
            if g_status == "present" and p_status == "present":
                present_tp += 1
            elif g_status != "present" and p_status == "present":
                present_fp += 1
            elif g_status == "present" and p_status != "present":
                present_fn += 1

            # Parameter accuracy (evaluate all gold params)
            g_params = g_info.get("params") or {}
            p_params = p_clause.get("params") or {}
            for k, gv in g_params.items():
                param_total += 1
                if k in p_params and _param_matches(gv, p_params[k]):
                    param_correct += 1
                else:
                    param_mismatches.append(
                        f"{bid_id}:{ctype}.{k} (gold={gv!r}, pred={p_params.get(k, '<missing>')!r})"
                    )

            # Page accuracy
            g_page = g_info.get("page")
            if g_page is not None:
                page_total += 1
                p_sources = p_clause.get("sources") or []
                p_pages = {s.get("page") for s in p_sources if isinstance(s, dict)}
                if g_page in p_pages:
                    page_correct += 1

    # Quote verification & invented-source check via pypdf
    pkg_dir = _find_package_dir(data_dir, gold, gold_path)
    pdf_cache: dict[str, list[str]] = {}
    valid_doc_ids: set[str] = set()
    if pkg_dir is not None:
        for pdf_file in pkg_dir.glob("*.pdf"):
            valid_doc_ids.add(pdf_file.name)
            pdf_cache[pdf_file.name] = _load_pdf_pages(pdf_file)

    sources_total = 0
    sources_verified = 0
    match_counts = {"exact": 0, "normalized": 0, "fuzzy": 0, "other": 0}
    invented_sources = 0
    invented_details: list[str] = []

    for b in pred_bid_objs:
        if not isinstance(b, dict):
            continue
        bid_id = b.get("bid_id") or ""
        for c in b.get("clauses") or []:
            if not isinstance(c, dict):
                continue
            ctype = c.get("type") or ""
            for src in c.get("sources") or []:
                if not isinstance(src, dict):
                    continue
                sources_total += 1
                mtype = src.get("match")
                if mtype in VALID_MATCHES:
                    sources_verified += 1
                    match_counts[mtype] += 1
                else:
                    match_counts["other"] += 1

                doc_id = src.get("doc_id") or ""
                quote = src.get("quote") or ""
                page_num = src.get("page") if isinstance(src.get("page"), int) else None

                if pkg_dir is not None:
                    if doc_id not in valid_doc_ids:
                        invented_sources += 1
                        invented_details.append(f"{bid_id}:{ctype} unknown doc_id={doc_id!r}")
                    elif not _quote_in_pages(quote, pdf_cache[doc_id], preferred_page=page_num):
                        invented_sources += 1
                        invented_details.append(
                            f"{bid_id}:{ctype} quote not found in {doc_id}: {quote[:60]!r}"
                        )
                else:
                    if not doc_id or not quote.strip():
                        invented_sources += 1
                        invented_details.append(f"{bid_id}:{ctype} empty doc_id or quote")

    # Leveling / ranking / recommendation checks
    level = review.get("level") or {}
    ranking = level.get("ranking") or []
    pred_best_bid = None
    if ranking and isinstance(ranking[0], dict):
        pred_best_bid = ranking[0].get("bid_id")
    if pred_best_bid is None:
        pred_best_bid = level.get("recommended_bid")

    pred_paper_lowest = level.get("paper_lowest_bid")
    pred_flipped = level.get("flipped")
    pred_rec = level.get("recommendation")

    exp_paper_lowest = gold.get("expected_paper_lowest")
    exp_best_bid = gold.get("expected_best_bid")
    exp_flip = gold.get("expected_flip")
    exp_rec = gold.get("expected_recommendation")

    # Cost & latency from run info (with fallback to bid totals)
    run_info = review.get("run") or {}
    model_name = run_info.get("model") or next(
        (b.get("model") for b in pred_bid_objs if isinstance(b, dict) and b.get("model")),
        "unknown",
    )
    cost_usd = run_info.get("cost_usd")
    if cost_usd is None:
        cost_usd = sum(float(b.get("cost_usd") or 0.0) for b in pred_bid_objs if isinstance(b, dict))
    latency_s = run_info.get("latency_s")
    if latency_s is None:
        latency_s = sum(float(b.get("latency_s") or 0.0) for b in pred_bid_objs if isinstance(b, dict))

    return {
        "package_id": pkg_id,
        "held_out": is_heldout,
        "review_path": str(review_path),
        "gold_path": str(gold_path),
        "status_correct": status_correct,
        "status_total": status_total,
        "confusion": confusion,
        "present_tp": present_tp,
        "present_fp": present_fp,
        "present_fn": present_fn,
        "param_correct": param_correct,
        "param_total": param_total,
        "param_mismatches": param_mismatches,
        "page_correct": page_correct,
        "page_total": page_total,
        "sources_total": sources_total,
        "sources_verified": sources_verified,
        "match_counts": match_counts,
        "invented_sources": invented_sources,
        "invented_details": invented_details,
        "paper_lowest_ok": pred_paper_lowest == exp_paper_lowest,
        "best_bid_ok": pred_best_bid == exp_best_bid,
        "flip_ok": pred_flipped == exp_flip,
        "recommendation_ok": pred_rec == exp_rec,
        "pred_paper_lowest": pred_paper_lowest,
        "exp_paper_lowest": exp_paper_lowest,
        "pred_best_bid": pred_best_bid,
        "exp_best_bid": exp_best_bid,
        "pred_flipped": pred_flipped,
        "exp_flip": exp_flip,
        "pred_rec": pred_rec,
        "exp_rec": exp_rec,
        "model": model_name,
        "cost_usd": float(cost_usd),
        "latency_s": float(latency_s),
    }


def _pct(num: int, den: int) -> str:
    if den == 0:
        return "N/A"
    return f"{100.0 * num / den:.1f}% ({num}/{den})"


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return prec, rec, f1


def aggregate_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    conf = {g: {p: 0 for p in STATUSES} for g in STATUSES}
    match_counts = {"exact": 0, "normalized": 0, "fuzzy": 0, "other": 0}
    for r in results:
        for g in STATUSES:
            for p in STATUSES:
                conf[g][p] += r["confusion"][g][p]
        for k in match_counts:
            match_counts[k] += r["match_counts"][k]

    return {
        "status_correct": sum(r["status_correct"] for r in results),
        "status_total": sum(r["status_total"] for r in results),
        "confusion": conf,
        "present_tp": sum(r["present_tp"] for r in results),
        "present_fp": sum(r["present_fp"] for r in results),
        "present_fn": sum(r["present_fn"] for r in results),
        "param_correct": sum(r["param_correct"] for r in results),
        "param_total": sum(r["param_total"] for r in results),
        "page_correct": sum(r["page_correct"] for r in results),
        "page_total": sum(r["page_total"] for r in results),
        "sources_total": sum(r["sources_total"] for r in results),
        "sources_verified": sum(r["sources_verified"] for r in results),
        "match_counts": match_counts,
        "invented_sources": sum(r["invented_sources"] for r in results),
        "flip_ok_count": sum(1 for r in results if r["flip_ok"]),
        "best_bid_ok_count": sum(1 for r in results if r["best_bid_ok"]),
        "rec_ok_count": sum(1 for r in results if r["recommendation_ok"]),
        "n_packages": len(results),
        "cost_usd": sum(r["cost_usd"] for r in results),
        "latency_s": sum(r["latency_s"] for r in results),
    }


def render_markdown(results: list[dict[str, Any]], agg: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# Fine Print Evaluation Report")
    lines.append("")
    lines.append("Generated by `eval/run_eval.py`. Every cited quote is independently re-verified against the source PDFs with `pypdf`.")
    lines.append("")

    # Overall summary table
    prec, rec, f1 = _prf(agg["present_tp"], agg["present_fp"], agg["present_fn"])
    lines.append("## Overall Summary")
    lines.append("")
    lines.append("| Metric | Score |")
    lines.append("|---|---|")
    lines.append(f"| Clause status accuracy | {_pct(agg['status_correct'], agg['status_total'])} |")
    lines.append(f"| Present-term precision / recall / F1 | {prec*100:.1f}% / {rec*100:.1f}% / {f1*100:.1f}% |")
    lines.append(f"| Parameter accuracy (numbers ≤1%, norm str, exact bool) | {_pct(agg['param_correct'], agg['param_total'])} |")
    lines.append(f"| Page accuracy | {_pct(agg['page_correct'], agg['page_total'])} |")
    lines.append(f"| Quote verification rate (exact/normalized/fuzzy) | {_pct(agg['sources_verified'], agg['sources_total'])} |")
    lines.append(f"| Invented-source count (target: 0) | **{agg['invented_sources']}** |")
    lines.append(f"| Flip detection accuracy | {_pct(agg['flip_ok_count'], agg['n_packages'])} |")
    lines.append(f"| Best-bid accuracy | {_pct(agg['best_bid_ok_count'], agg['n_packages'])} |")
    lines.append(f"| Recommendation accuracy | {_pct(agg['rec_ok_count'], agg['n_packages'])} |")
    lines.append(f"| Total cost / latency | ${agg['cost_usd']:.4f} / {agg['latency_s']:.2f}s |")
    lines.append("")

    # Overall confusion matrix
    lines.append("### Status Confusion Matrix (Overall)")
    lines.append("")
    lines.append("| Gold \\ Pred | present | silent | ambiguous |")
    lines.append("|---|---:|---:|---:|")
    for g in STATUSES:
        row = agg["confusion"][g]
        lines.append(f"| **{g}** | {row['present']} | {row['silent']} | {row['ambiguous']} |")
    lines.append("")

    # Per-package breakdown
    lines.append("## Per-Package Results")
    lines.append("")
    for r in results:
        tag = " *(held-out)*" if r["held_out"] else " *(dev)*"
        p_prec, p_rec, p_f1 = _prf(r["present_tp"], r["present_fp"], r["present_fn"])
        lines.append(f"### Package `{r['package_id']}`{tag}")
        lines.append("")
        lines.append("| Metric | Result |")
        lines.append("|---|---|")
        lines.append(f"| Clause status accuracy | {_pct(r['status_correct'], r['status_total'])} |")
        lines.append(f"| Present-term precision / recall / F1 | {p_prec*100:.1f}% / {p_rec*100:.1f}% / {p_f1*100:.1f}% |")
        lines.append(f"| Parameter accuracy | {_pct(r['param_correct'], r['param_total'])} |")
        lines.append(f"| Page accuracy | {_pct(r['page_correct'], r['page_total'])} |")
        mc = r["match_counts"]
        lines.append(
            f"| Quote verification rate | {_pct(r['sources_verified'], r['sources_total'])} "
            f"(exact={mc['exact']}, normalized={mc['normalized']}, fuzzy={mc['fuzzy']}) |"
        )
        lines.append(f"| Invented-source count | **{r['invented_sources']}** |")
        lines.append(f"| Paper-lowest bid | {'PASS' if r['paper_lowest_ok'] else 'FAIL'} (pred=`{r['pred_paper_lowest']}`, exp=`{r['exp_paper_lowest']}`) |")
        lines.append(f"| Best risk-adjusted bid | {'PASS' if r['best_bid_ok'] else 'FAIL'} (pred=`{r['pred_best_bid']}`, exp=`{r['exp_best_bid']}`) |")
        lines.append(f"| Ranking flip | {'PASS' if r['flip_ok'] else 'FAIL'} (pred=`{r['pred_flipped']}`, exp=`{r['exp_flip']}`) |")
        lines.append(f"| Recommendation | {'PASS' if r['recommendation_ok'] else 'FAIL'} (pred=`{r['pred_rec']}`, exp=`{r['exp_rec']}`) |")
        lines.append(f"| Run info | model=`{r['model']}`, cost=${r['cost_usd']:.4f}, latency={r['latency_s']:.2f}s |")
        lines.append("")

        lines.append("#### Confusion Matrix")
        lines.append("")
        lines.append("| Gold \\ Pred | present | silent | ambiguous |")
        lines.append("|---|---:|---:|---:|")
        for g in STATUSES:
            row = r["confusion"][g]
            lines.append(f"| **{g}** | {row['present']} | {row['silent']} | {row['ambiguous']} |")
        lines.append("")

        if r["param_mismatches"]:
            lines.append("<details><summary>Parameter mismatches</summary>")
            lines.append("")
            for m in r["param_mismatches"][:30]:
                lines.append(f"- `{m}`")
            lines.append("")
            lines.append("</details>")
            lines.append("")

        if r["invented_details"]:
            lines.append("#### Invented Sources Detected")
            lines.append("")
            for d in r["invented_details"][:20]:
                lines.append(f"- `{d}`")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Score Fine Print review.json files against gold JSON labels and write docs/EVAL.md."
    )
    parser.add_argument(
        "pairs",
        nargs="+",
        help="Alternating pairs of <review.json> <gold.json> paths.",
    )
    parser.add_argument(
        "--out",
        default=str(REPO_ROOT / "docs" / "EVAL.md"),
        help="Path to write Markdown evaluation report (default: docs/EVAL.md).",
    )
    parser.add_argument(
        "--data-dir",
        default=str(REPO_ROOT / "data"),
        help="Root data directory containing package folders with PDFs (default: data/).",
    )
    args = parser.parse_args(argv)

    if len(args.pairs) % 2 != 0:
        parser.error("Arguments must be alternating pairs of <review.json> <gold.json>.")

    data_dir = Path(args.data_dir)
    results: list[dict[str, Any]] = []
    for i in range(0, len(args.pairs), 2):
        rev_p = Path(args.pairs[i])
        gold_p = Path(args.pairs[i + 1])
        results.append(evaluate_package(rev_p, gold_p, data_dir))

    agg = aggregate_results(results)
    md = render_markdown(results, agg)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")

    # Compact stdout summary
    prec, rec, f1 = _prf(agg["present_tp"], agg["present_fp"], agg["present_fn"])
    print("=== Fine Print Eval Summary ===")
    for r in results:
        tag = " [held-out]" if r["held_out"] else " [dev]"
        print(
            f"- {r['package_id']}{tag}: "
            f"status={_pct(r['status_correct'], r['status_total'])}, "
            f"params={_pct(r['param_correct'], r['param_total'])}, "
            f"page={_pct(r['page_correct'], r['page_total'])}, "
            f"verified={_pct(r['sources_verified'], r['sources_total'])}, "
            f"invented={r['invented_sources']}, "
            f"flip={'OK' if r['flip_ok'] else 'FAIL'}, "
            f"best={'OK' if r['best_bid_ok'] else 'FAIL'}, "
            f"rec={'OK' if r['recommendation_ok'] else 'FAIL'}"
        )
    print(
        f"OVERALL: status={_pct(agg['status_correct'], agg['status_total'])}, "
        f"present P/R/F1={prec*100:.1f}%/{rec*100:.1f}%/{f1*100:.1f}%, "
        f"params={_pct(agg['param_correct'], agg['param_total'])}, "
        f"invented={agg['invented_sources']}, "
        f"cost=${agg['cost_usd']:.4f}, latency={agg['latency_s']:.2f}s"
    )
    print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
