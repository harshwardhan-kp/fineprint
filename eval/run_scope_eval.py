#!/usr/bin/env python3
"""Evaluate Fine Print scope-leveling outputs against hand-labelled gold scope JSON files.

Usage:
    .venv/bin/python eval/run_scope_eval.py \\
        out/switchgear_480v/review.json eval/gold_scope_switchgear_480v.json \\
        out/chillers_hq/review.json eval/gold_scope_chillers_hq.json \\
        [--out docs/SCOPE_EVAL.md]

Reads review.json["scope_bids"] and review.json["scope"]["gaps"], independently
re-verifies every cited quote against the source PDFs using pypdf, prints a
summary to stdout, and writes a Markdown report to docs/SCOPE_EVAL.md.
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
SCOPE_STATUSES = (
    "included",
    "excluded",
    "by_others",
    "allowance",
    "optional",
    "qualified",
)
INCLUDED_EQUIV = {"included", "allowance"}
FUZZY_THRESHOLD = 0.90


# ---------------------------------------------------------------------------
# Independent PDF text extraction & quote verification (pypdf)
# ---------------------------------------------------------------------------

def _normalize_text(text: str) -> str:
    t = text.lower()
    t = (
        t.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    t = t.replace("\u2013", "-").replace("\u2014", "-").replace("\u00a0", " ")
    t = re.sub(r"-\s*\n\s*", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _load_pdf_pages(pdf_path: Path) -> list[str]:
    reader = PdfReader(str(pdf_path))
    return [(p.extract_text() or "") for p in reader.pages]


def _verify_quote_in_pages(
    quote: str,
    pages: list[str],
    preferred_page: int | None = None,
) -> tuple[bool, str, int | None]:
    """Return (verified, match_tier, matched_page_1based).

    match_tier is one of: 'exact', 'normalized', 'fuzzy', 'failed'.
    """
    if not isinstance(quote, str) or not quote.strip() or not pages:
        return False, "failed", None

    norm_q = _normalize_text(quote)
    if not norm_q:
        return False, "failed", None

    indices = list(range(len(pages)))
    if (
        isinstance(preferred_page, int)
        and not isinstance(preferred_page, bool)
        and 1 <= preferred_page <= len(pages)
    ):
        p_idx = preferred_page - 1
        indices = [p_idx] + [i for i in indices if i != p_idx]

    # 1. Exact substring match
    for idx in indices:
        if quote in pages[idx]:
            return True, "exact", idx + 1

    # 2. Whitespace/punctuation-normalized substring match
    norm_pages: dict[int, str] = {}
    for idx in indices:
        np = _normalize_text(pages[idx])
        norm_pages[idx] = np
        if norm_q in np:
            return True, "normalized", idx + 1

    # 3. Sliding-window difflib ratio >= 0.90 on normalized text
    q_len = len(norm_q)
    if q_len < 6:
        return False, "failed", None

    step = max(1, min(10, q_len // 8))
    for idx in indices:
        np = norm_pages[idx]
        if not np:
            continue
        for win_extra in (0, 8):
            win = q_len + win_extra
            for start in range(0, max(1, len(np) - q_len + 1), step):
                chunk = np[start : start + win]
                if not chunk:
                    continue
                ratio = difflib.SequenceMatcher(None, norm_q, chunk).ratio()
                if ratio >= FUZZY_THRESHOLD:
                    return True, "fuzzy", idx + 1

    return False, "failed", None


def _find_package_dir(
    data_dir: Path,
    gold: dict[str, Any],
    gold_path: Path,
) -> Path | None:
    if not data_dir.exists():
        return None
    gold_stems = set((gold.get("bids") or {}).keys())
    for sub in sorted(data_dir.iterdir()):
        if not sub.is_dir():
            continue
        pdf_stems = {p.stem for p in sub.glob("*.pdf")}
        if gold_stems and gold_stems.issubset(pdf_stems):
            return sub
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
    name = gold_path.stem
    for prefix in ("gold_scope_", "gold_"):
        if name.startswith(prefix):
            name = name[len(prefix) :]
            break
    cand = data_dir / name
    if cand.is_dir():
        return cand
    return None


def _stem_id(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if s.lower().endswith(".pdf"):
        s = Path(s).stem
    return s


def _norm_status(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    return val.strip().lower().replace("-", "_").replace(" ", "_")


def _price_within_1pct(gold_price: float, pred_price: Any) -> bool:
    if pred_price is None or isinstance(pred_price, bool):
        return False
    if not isinstance(pred_price, (int, float)):
        return False
    if gold_price == 0:
        return abs(float(pred_price)) <= 1e-6
    return abs(float(pred_price) - float(gold_price)) / abs(float(gold_price)) <= 0.01


def _is_held_out(pkg_id: str, gold_path: Path) -> bool:
    hay = f"{pkg_id} {gold_path.name}".lower()
    return "chiller" in hay or "chlr" in hay


def _pct(num: int, den: int) -> str:
    if den == 0:
        return "N/A (0/0)"
    return f"{100.0 * num / den:.1f}% ({num}/{den})"


def _f1(prec_num: int, prec_den: int, rec_num: int, rec_den: int) -> str:
    if prec_den == 0 or rec_den == 0:
        return "N/A"
    p = prec_num / prec_den
    r = rec_num / rec_den
    if p + r == 0:
        return "0.0%"
    return f"{100.0 * 2 * p * r / (p + r):.1f}%"


# ---------------------------------------------------------------------------
# Core package evaluation
# ---------------------------------------------------------------------------

def evaluate_package(
    review_path: Path,
    gold_path: Path,
    data_dir: Path,
) -> dict[str, Any]:
    review = json.loads(review_path.read_text(encoding="utf-8"))
    if not isinstance(review, dict):
        review = {}
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    if not isinstance(gold, dict):
        gold = {}

    pkg_id = str(gold.get("package_id") or review.get("package_id") or gold_path.stem)
    held_out = _is_held_out(pkg_id, gold_path)

    pkg_dir = _find_package_dir(data_dir, gold, gold_path)
    pdf_pages: dict[str, list[str]] = {}
    if pkg_dir is not None:
        for pdf in sorted(pkg_dir.glob("*.pdf")):
            pages = _load_pdf_pages(pdf)
            pdf_pages[pdf.stem] = pages
            pdf_pages[pdf.name] = pages

    gold_bids_raw = gold.get("bids") or {}
    if not isinstance(gold_bids_raw, dict):
        gold_bids_raw = {}

    # Flatten gold items: (bid_id, category) -> spec dict
    gold_items: dict[tuple[str, str], dict[str, Any]] = {}
    gold_bid_ids: list[str] = []
    for bid_id, cats in gold_bids_raw.items():
        bid_key = _stem_id(bid_id)
        gold_bid_ids.append(bid_key)
        if not isinstance(cats, dict):
            continue
        for cat, spec in cats.items():
            if not isinstance(spec, dict):
                continue
            gold_items[(bid_key, str(cat).strip())] = spec

    # Parse predicted scope_bids robustly
    scope_bids_raw = review.get("scope_bids")
    if not isinstance(scope_bids_raw, list):
        scope_bids_raw = []

    pred_items: dict[tuple[str, str], dict[str, Any]] = {}
    all_pred_records: list[tuple[str, str, dict[str, Any]]] = []
    duplicate_preds: list[str] = []
    scope_cost_usd = 0.0
    scope_latency_s = 0.0
    models_seen: list[str] = []

    for bs in scope_bids_raw:
        if not isinstance(bs, dict):
            continue
        bid_id = _stem_id(bs.get("bid_id") or bs.get("doc_id") or "")
        doc_id = str(bs.get("doc_id") or bs.get("bid_id") or "")
        if isinstance(bs.get("cost_usd"), (int, float)) and not isinstance(bs.get("cost_usd"), bool):
            scope_cost_usd += float(bs["cost_usd"])
        if isinstance(bs.get("latency_s"), (int, float)) and not isinstance(bs.get("latency_s"), bool):
            scope_latency_s = max(scope_latency_s, float(bs["latency_s"]))
        if isinstance(bs.get("model"), str) and bs["model"].strip():
            if bs["model"].strip() not in models_seen:
                models_seen.append(bs["model"].strip())

        items = bs.get("items")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            cat = str(item.get("category") or "").strip()
            if not cat:
                continue
            rec = dict(item)
            rec["_bid_id"] = bid_id
            rec["_doc_id"] = doc_id
            all_pred_records.append((bid_id, cat, rec))
            key = (bid_id, cat)
            if key in pred_items:
                duplicate_preds.append(f"{bid_id}:{cat}")
            else:
                pred_items[key] = rec

    # 1. Recall, status accuracy, price accuracy, page accuracy
    gold_total = len(gold_items)
    found_count = 0
    status_correct = 0
    price_total = 0
    price_correct = 0
    page_total = 0
    page_correct = 0

    confusion: dict[str, dict[str, int]] = {
        g: {p: 0 for p in list(SCOPE_STATUSES) + ["other"]} for g in SCOPE_STATUSES
    }
    missed_gold: list[str] = []
    status_mismatches: list[str] = []
    price_mismatches: list[str] = []
    page_mismatches: list[str] = []

    for (bid_id, cat), gspec in gold_items.items():
        g_status = _norm_status(gspec.get("status"))
        g_price = gspec.get("price")
        g_page = gspec.get("page")

        has_gold_price = (
            g_price is not None
            and not isinstance(g_price, bool)
            and isinstance(g_price, (int, float))
        )
        if has_gold_price:
            price_total += 1

        pred = pred_items.get((bid_id, cat))
        if pred is None:
            missed_gold.append(f"{bid_id}:{cat} (gold={g_status}, page={g_page})")
            if has_gold_price:
                price_mismatches.append(
                    f"{bid_id}:{cat} (gold=${g_price:,.2f}, pred=MISSING)"
                )
            continue

        found_count += 1
        p_status = _norm_status(pred.get("status"))
        if g_status in confusion:
            col = p_status if p_status in SCOPE_STATUSES else "other"
            confusion[g_status][col] += 1

        if p_status == g_status:
            status_correct += 1
        else:
            status_mismatches.append(
                f"{bid_id}:{cat} (gold={g_status}, pred={p_status or 'MISSING'})"
            )

        if has_gold_price:
            p_price = pred.get("price")
            if _price_within_1pct(float(g_price), p_price):
                price_correct += 1
            else:
                price_mismatches.append(
                    f"{bid_id}:{cat} (gold={g_price}, pred={p_price})"
                )

        if isinstance(g_page, int) and not isinstance(g_page, bool):
            page_total += 1
            sources = pred.get("sources")
            pred_pages = []
            if isinstance(sources, list):
                for s in sources:
                    if isinstance(s, dict) and isinstance(s.get("page"), int) and not isinstance(s.get("page"), bool):
                        pred_pages.append(s["page"])
            if g_page in pred_pages:
                page_correct += 1
            else:
                page_mismatches.append(
                    f"{bid_id}:{cat} (gold_page={g_page}, pred_pages={pred_pages})"
                )

    # 2. Precision & extras
    pred_total = len(pred_items)
    pred_in_gold = sum(1 for k in pred_items if k in gold_items)
    extras: list[dict[str, Any]] = []
    for (bid_id, cat), prec in sorted(pred_items.items()):
        if (bid_id, cat) not in gold_items:
            srcs = prec.get("sources")
            first_page = None
            if isinstance(srcs, list) and srcs and isinstance(srcs[0], dict):
                first_page = srcs[0].get("page")
            extras.append(
                {
                    "bid_id": bid_id,
                    "category": cat,
                    "status": _norm_status(prec.get("status")),
                    "label": str(prec.get("label") or ""),
                    "price": prec.get("price"),
                    "page": first_page,
                }
            )

    # 3. Quote verification & invented-source count across all predicted items
    quotes_total = 0
    quotes_verified = 0
    tier_counts = {"exact": 0, "normalized": 0, "fuzzy": 0}
    invented_sources: list[str] = []
    items_without_sources: list[str] = []

    for bid_id, cat, prec in all_pred_records:
        sources = prec.get("sources")
        if not isinstance(sources, list) or len(sources) == 0:
            items_without_sources.append(f"{bid_id}:{cat}")
            continue
        for src in sources:
            quotes_total += 1
            if not isinstance(src, dict):
                invented_sources.append(f"{bid_id}:{cat} (malformed source entry)")
                continue
            quote = src.get("quote")
            page = src.get("page")
            doc_id = str(src.get("doc_id") or prec.get("_doc_id") or bid_id)
            doc_stem = _stem_id(doc_id)

            pages = (
                pdf_pages.get(doc_id)
                or pdf_pages.get(doc_stem)
                or pdf_pages.get(bid_id)
            )
            if pages is None:
                invented_sources.append(
                    f"{bid_id}:{cat} (unknown PDF doc_id={doc_id!r}, page={page})"
                )
                continue

            if (
                isinstance(page, int)
                and not isinstance(page, bool)
                and (page < 1 or page > len(pages))
            ):
                invented_sources.append(
                    f"{bid_id}:{cat} (out-of-range page={page} for {doc_stem}, max={len(pages)})"
                )
                continue

            pref_page = page if isinstance(page, int) and not isinstance(page, bool) else None
            ok, tier, _matched_p = _verify_quote_in_pages(
                quote if isinstance(quote, str) else "",
                pages,
                preferred_page=pref_page,
            )
            if ok:
                quotes_verified += 1
                tier_counts[tier] += 1
            else:
                snippet = str(quote or "").replace("\n", " ")[:90]
                invented_sources.append(
                    f"{bid_id}:{cat} (p.{page}): {snippet!r}"
                )

    # 4. Gap check: gold categories included by >=1 bid and excluded/omitted/etc. by another
    all_gold_cats = sorted({cat for (_, cat) in gold_items})
    expected_gaps: set[tuple[str, str]] = set()
    for cat in all_gold_cats:
        includers = [
            b
            for b in gold_bid_ids
            if _norm_status((gold_items.get((b, cat)) or {}).get("status"))
            in INCLUDED_EQUIV
        ]
        if not includers:
            continue
        for b in gold_bid_ids:
            st = _norm_status((gold_items.get((b, cat)) or {}).get("status"))
            if st not in INCLUDED_EQUIV:
                expected_gaps.add((b, cat))

    scope_obj = review.get("scope")
    pred_gaps_raw = (
        scope_obj.get("gaps") if isinstance(scope_obj, dict) else None
    )
    pred_gaps: set[tuple[str, str]] = set()
    if isinstance(pred_gaps_raw, list):
        for g in pred_gaps_raw:
            if not isinstance(g, dict):
                continue
            gb = _stem_id(g.get("bid_id") or "")
            gc = str(g.get("category") or "").strip()
            if gb and gc:
                pred_gaps.add((gb, gc))

    gaps_matched = expected_gaps & pred_gaps
    gaps_missed = sorted(expected_gaps - pred_gaps)
    gaps_extra = sorted(pred_gaps - expected_gaps)

    # Extract run info if present
    run_info = review.get("run") if isinstance(review.get("run"), dict) else {}
    if isinstance(run_info.get("scope_cost_usd"), (int, float)):
        scope_cost_usd = float(run_info["scope_cost_usd"])

    return {
        "package_id": pkg_id,
        "held_out": held_out,
        "review_path": str(review_path),
        "gold_path": str(gold_path),
        "pdf_dir": str(pkg_dir) if pkg_dir else None,
        "gold_total": gold_total,
        "found_count": found_count,
        "pred_total": pred_total,
        "pred_in_gold": pred_in_gold,
        "status_correct": status_correct,
        "price_total": price_total,
        "price_correct": price_correct,
        "page_total": page_total,
        "page_correct": page_correct,
        "quotes_total": quotes_total,
        "quotes_verified": quotes_verified,
        "tier_counts": tier_counts,
        "invented_sources": invented_sources,
        "items_without_sources": items_without_sources,
        "duplicate_preds": duplicate_preds,
        "confusion": confusion,
        "missed_gold": missed_gold,
        "extras": extras,
        "status_mismatches": status_mismatches,
        "price_mismatches": price_mismatches,
        "page_mismatches": page_mismatches,
        "expected_gaps_count": len(expected_gaps),
        "pred_gaps_count": len(pred_gaps),
        "gaps_matched_count": len(gaps_matched),
        "gaps_missed": [f"{b}:{c}" for b, c in gaps_missed],
        "gaps_extra": [f"{b}:{c}" for b, c in gaps_extra],
        "scope_cost_usd": scope_cost_usd,
        "scope_latency_s": scope_latency_s,
        "models": models_seen,
    }


# ---------------------------------------------------------------------------
# Aggregation & Markdown rendering
# ---------------------------------------------------------------------------

def aggregate_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    agg: dict[str, Any] = {
        "gold_total": sum(r["gold_total"] for r in results),
        "found_count": sum(r["found_count"] for r in results),
        "pred_total": sum(r["pred_total"] for r in results),
        "pred_in_gold": sum(r["pred_in_gold"] for r in results),
        "status_correct": sum(r["status_correct"] for r in results),
        "price_total": sum(r["price_total"] for r in results),
        "price_correct": sum(r["price_correct"] for r in results),
        "page_total": sum(r["page_total"] for r in results),
        "page_correct": sum(r["page_correct"] for r in results),
        "quotes_total": sum(r["quotes_total"] for r in results),
        "quotes_verified": sum(r["quotes_verified"] for r in results),
        "tier_counts": {
            t: sum(r["tier_counts"][t] for r in results)
            for t in ("exact", "normalized", "fuzzy")
        },
        "invented_count": sum(len(r["invented_sources"]) for r in results),
        "items_without_sources_count": sum(
            len(r["items_without_sources"]) for r in results
        ),
        "expected_gaps_count": sum(r["expected_gaps_count"] for r in results),
        "pred_gaps_count": sum(r["pred_gaps_count"] for r in results),
        "gaps_matched_count": sum(r["gaps_matched_count"] for r in results),
        "scope_cost_usd": sum(r["scope_cost_usd"] for r in results),
        "scope_latency_s": sum(r["scope_latency_s"] for r in results),
        "confusion": {
            g: {
                p: sum(r["confusion"][g][p] for r in results)
                for p in list(SCOPE_STATUSES) + ["other"]
            }
            for g in SCOPE_STATUSES
        },
    }
    return agg


def _render_confusion_md(confusion: dict[str, dict[str, int]]) -> list[str]:
    cols = list(SCOPE_STATUSES)
    has_other = any(confusion[g]["other"] > 0 for g in SCOPE_STATUSES)
    if has_other:
        cols.append("other")
    header = "| Gold \\\\ Pred | " + " | ".join(cols) + " |"
    sep = "|---|" + "|".join(["---:"] * len(cols)) + "|"
    lines = [header, sep]
    for g in SCOPE_STATUSES:
        row_vals = [str(confusion[g][c]) for c in cols]
        lines.append(f"| **{g}** | " + " | ".join(row_vals) + " |")
    return lines


def render_markdown(results: list[dict[str, Any]], agg: dict[str, Any]) -> str:
    lines: list[str] = [
        "# Fine Print Scope Evaluation Report",
        "",
        "Generated by `eval/run_scope_eval.py`. Every cited quote is independently re-verified against the source PDFs with `pypdf` (exact substring, whitespace-normalized substring, or sliding-window `difflib` ratio ≥ 0.90).",
        "",
        "## Overall Summary",
        "",
        "| Metric | Score |",
        "|---|---|",
        f"| Scope recall (gold `(bid, category)` found) | {_pct(agg['found_count'], agg['gold_total'])} |",
        f"| Scope precision (pred `(bid, category)` in gold) | {_pct(agg['pred_in_gold'], agg['pred_total'])} |",
        f"| Scope F1 | {_f1(agg['pred_in_gold'], agg['pred_total'], agg['found_count'], agg['gold_total'])} |",
        f"| Status accuracy (on found) | {_pct(agg['status_correct'], agg['found_count'])} |",
        f"| Price accuracy (≤ 1% where gold has price) | {_pct(agg['price_correct'], agg['price_total'])} |",
        f"| Page accuracy (on found) | {_pct(agg['page_correct'], agg['page_total'])} |",
        f"| Quote verification rate | {_pct(agg['quotes_verified'], agg['quotes_total'])} (exact={agg['tier_counts']['exact']}, normalized={agg['tier_counts']['normalized']}, fuzzy={agg['tier_counts']['fuzzy']}) |",
        f"| Invented-source count (target: 0) | **{agg['invented_count']}** |",
        f"| Gap recall (gold gaps in `scope.gaps`) | {_pct(agg['gaps_matched_count'], agg['expected_gaps_count'])} |",
        f"| Gap precision (`scope.gaps` in gold gaps) | {_pct(agg['gaps_matched_count'], agg['pred_gaps_count'])} |",
    ]
    if agg["items_without_sources_count"] > 0:
        lines.append(
            f"| Predicted items with 0 sources | {agg['items_without_sources_count']} |"
        )
    if agg["scope_cost_usd"] > 0 or agg["scope_latency_s"] > 0:
        lines.append(
            f"| Scope cost / max-bid latency sum | ${agg['scope_cost_usd']:.4f} / {agg['scope_latency_s']:.2f}s |"
        )

    lines.extend(["", "### Status Confusion Matrix (Overall, on Found Items)", ""])
    lines.extend(_render_confusion_md(agg["confusion"]))
    lines.extend(["", "## Per-Package Results", ""])

    for r in results:
        tag = "*(held-out)*" if r["held_out"] else "*(dev)*"
        lines.extend(
            [
                f"### Package `{r['package_id']}` {tag}",
                "",
                "| Metric | Result |",
                "|---|---|",
                f"| Scope recall | {_pct(r['found_count'], r['gold_total'])} |",
                f"| Scope precision | {_pct(r['pred_in_gold'], r['pred_total'])} |",
                f"| Scope F1 | {_f1(r['pred_in_gold'], r['pred_total'], r['found_count'], r['gold_total'])} |",
                f"| Status accuracy (on found) | {_pct(r['status_correct'], r['found_count'])} |",
                f"| Price accuracy (≤ 1% where gold has price) | {_pct(r['price_correct'], r['price_total'])} |",
                f"| Page accuracy (on found) | {_pct(r['page_correct'], r['page_total'])} |",
                f"| Quote verification rate | {_pct(r['quotes_verified'], r['quotes_total'])} (exact={r['tier_counts']['exact']}, normalized={r['tier_counts']['normalized']}, fuzzy={r['tier_counts']['fuzzy']}) |",
                f"| Invented-source count | **{len(r['invented_sources'])}** |",
                f"| Gap recall | {_pct(r['gaps_matched_count'], r['expected_gaps_count'])} |",
                f"| Gap precision | {_pct(r['gaps_matched_count'], r['pred_gaps_count'])} |",
            ]
        )
        if r["models"] or r["scope_cost_usd"] > 0:
            model_str = ", ".join(r["models"]) if r["models"] else "unknown"
            lines.append(
                f"| Run info | model=`{model_str}`, cost=${r['scope_cost_usd']:.4f}, latency={r['scope_latency_s']:.2f}s |"
            )

        lines.extend(["", "#### Status Confusion Matrix", ""])
        lines.extend(_render_confusion_md(r["confusion"]))
        lines.append("")

        def _add_details(title: str, items: list[str]) -> None:
            if not items:
                return
            lines.append(f"<details><summary>{title} ({len(items)})</summary>")
            lines.append("")
            for it in items:
                lines.append(f"- `{it}`")
            lines.append("")
            lines.append("</details>")
            lines.append("")

        _add_details("Missed gold scope items", r["missed_gold"])
        if r["extras"]:
            extra_strs = [
                f"{e['bid_id']}:{e['category']} (status={e['status']}, price={e['price']}, page={e['page']}, label={e['label']!r})"
                for e in r["extras"]
            ]
            _add_details("Extra predicted scope items (for human review)", extra_strs)
        _add_details("Status mismatches", r["status_mismatches"])
        _add_details("Price mismatches", r["price_mismatches"])
        _add_details("Page mismatches", r["page_mismatches"])
        _add_details("Invented / unverified sources", r["invented_sources"])
        _add_details("Predicted items with no sources", r["items_without_sources"])
        _add_details("Missed expected gaps", r["gaps_missed"])
        _add_details("Extra predicted gaps", r["gaps_extra"])

    return "\n".join(lines).rstrip() + "\n"


def print_stdout_summary(results: list[dict[str, Any]], agg: dict[str, Any]) -> None:
    print("=" * 72)
    print("FINE PRINT SCOPE EVAL SUMMARY")
    print("=" * 72)
    for r in results:
        tag = "held-out" if r["held_out"] else "dev"
        print(f"\nPackage {r['package_id']} ({tag}):")
        print(f"  Recall:         {_pct(r['found_count'], r['gold_total'])}")
        print(f"  Precision:      {_pct(r['pred_in_gold'], r['pred_total'])}")
        print(f"  Status acc:     {_pct(r['status_correct'], r['found_count'])}")
        print(f"  Price acc (1%): {_pct(r['price_correct'], r['price_total'])}")
        print(f"  Page acc:       {_pct(r['page_correct'], r['page_total'])}")
        print(
            f"  Quote verify:   {_pct(r['quotes_verified'], r['quotes_total'])} "
            f"(exact={r['tier_counts']['exact']}, norm={r['tier_counts']['normalized']}, fuzzy={r['tier_counts']['fuzzy']})"
        )
        print(f"  Invented src:   {len(r['invented_sources'])}")
        print(
            f"  Gap check:      recall={_pct(r['gaps_matched_count'], r['expected_gaps_count'])}, "
            f"precision={_pct(r['gaps_matched_count'], r['pred_gaps_count'])}"
        )
        if r["extras"]:
            print(f"  Extra preds ({len(r['extras'])}):")
            for e in r["extras"][:10]:
                print(
                    f"    - {e['bid_id']}:{e['category']} ({e['status']}, price={e['price']}, p.{e['page']})"
                )
            if len(r["extras"]) > 10:
                print(f"    ... and {len(r['extras']) - 10} more")

    print("\n" + "-" * 72)
    print("OVERALL:")
    print(f"  Recall:         {_pct(agg['found_count'], agg['gold_total'])}")
    print(f"  Precision:      {_pct(agg['pred_in_gold'], agg['pred_total'])}")
    print(f"  Status acc:     {_pct(agg['status_correct'], agg['found_count'])}")
    print(f"  Price acc (1%): {_pct(agg['price_correct'], agg['price_total'])}")
    print(f"  Page acc:       {_pct(agg['page_correct'], agg['page_total'])}")
    print(
        f"  Quote verify:   {_pct(agg['quotes_verified'], agg['quotes_total'])} "
        f"(exact={agg['tier_counts']['exact']}, norm={agg['tier_counts']['normalized']}, fuzzy={agg['tier_counts']['fuzzy']})"
    )
    print(f"  Invented src:   {agg['invented_count']}")
    print(
        f"  Gap check:      recall={_pct(agg['gaps_matched_count'], agg['expected_gaps_count'])}, "
        f"precision={_pct(agg['gaps_matched_count'], agg['pred_gaps_count'])}"
    )
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate Fine Print scope leveling outputs against gold scope JSON files."
    )
    parser.add_argument(
        "pairs",
        nargs="+",
        help="Alternating <review.json> <gold_scope.json> paths.",
    )
    parser.add_argument(
        "--out",
        default=str(REPO_ROOT / "docs" / "SCOPE_EVAL.md"),
        help="Output path for Markdown report (default: docs/SCOPE_EVAL.md). Pass '-' to skip writing.",
    )
    parser.add_argument(
        "--data-dir",
        default=str(REPO_ROOT / "data"),
        help="Directory containing package PDF folders (default: data/).",
    )
    args = parser.parse_args(argv)

    if len(args.pairs) % 2 != 0:
        parser.error("Arguments must be alternating pairs of <review.json> <gold_scope.json>.")

    data_dir = Path(args.data_dir)
    results: list[dict[str, Any]] = []
    for i in range(0, len(args.pairs), 2):
        rev_p = Path(args.pairs[i])
        gold_p = Path(args.pairs[i + 1])
        if not rev_p.exists():
            print(f"ERROR: review file not found: {rev_p}", file=sys.stderr)
            return 2
        if not gold_p.exists():
            print(f"ERROR: gold file not found: {gold_p}", file=sys.stderr)
            return 2
        results.append(evaluate_package(rev_p, gold_p, data_dir))

    agg = aggregate_results(results)
    print_stdout_summary(results, agg)

    if args.out and args.out != "-":
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(render_markdown(results, agg), encoding="utf-8")
        print(f"\nWrote Markdown report to {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
