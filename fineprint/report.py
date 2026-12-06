"""Self-contained, print-friendly HTML report generator for Fine Print."""

from __future__ import annotations

import html
import json
import math
from typing import Any

from fineprint.schema import (
    CLAUSE_LABELS,
    CLAUSE_TYPES,
    CRITICAL_CLAUSE_TYPES,
    BidExposure,
    BidTerms,
    Clause,
    ClauseExposure,
    PackageReview,
)


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _usd(val: float | None) -> str:
    if val is None:
        return "N/A"
    if abs(val) < 0.5:
        return "$0"
    return f"${val:,.0f}"


def _usd_delta(val: float) -> str:
    if abs(val) < 0.5:
        return "$0"
    sign = "+" if val > 0 else "-"
    return f"{sign}${abs(val):,.0f}"


def _pct(val: float) -> str:
    return f"{val * 100:.0f}%"


def _short_param_summary(clause: Clause) -> str:
    if clause.status == "silent":
        return "Not addressed"
    p = clause.params
    t = clause.type
    if t == "base_price":
        return _usd(p.get("total")) if p.get("total") is not None else "Unverified"
    if t == "price_validity":
        if p.get("days") is not None:
            return f"{p['days']}d validity"
        if p.get("expiry_date"):
            return f"Exp {p['expiry_date']}"
    if t == "escalation":
        idx = str(p.get("index") or "")
        if idx.lower() in {"none", "fixed", "firm", "n/a"}:
            return "Firm fixed"
        cap = p.get("cap_pct")
        cap_s = f"cap {float(cap):g}%" if cap is not None else "UNCAPPED"
        share = p.get("share_pct")
        share_s = f"{float(share):g}% of price" if share is not None else "Indexed"
        return f"{share_s} · {cap_s}"
    if t == "liquidated_damages":
        if p.get("excluded") is True:
            return "Excluded"
        r = p.get("rate_per_week_pct")
        c = p.get("cap_pct")
        if r is not None:
            cs = f", {float(c):g}% cap" if c is not None else ""
            return f"{float(r):g}%/wk{cs}"
    if t == "lead_time":
        lo, hi = p.get("weeks_min"), p.get("weeks_max")
        if lo is not None and hi is not None:
            return f"{lo}w" if lo == hi else f"{lo}-{hi}w"
        if lo is not None:
            return f"{lo}w"
    if t == "warranty":
        m = p.get("months")
        s = str(p.get("starts") or "")
        if m is not None:
            return f"{m}m ({s[:10]})" if s else f"{m}m"
    if t == "delivery_terms":
        fi = p.get("freight_included")
        inc = str(p.get("incoterm_or_fob") or "")
        if fi is False:
            return "Freight excl."
        if fi is True:
            return "Freight incl."
        return inc[:18] or "Stated"
    if t == "payment_terms":
        d = p.get("deposit_pct")
        n = p.get("net_days")
        parts = []
        if d is not None:
            parts.append(f"{float(d):g}% dep")
        if n is not None:
            parts.append(f"Net {n}")
        return ", ".join(parts) or "Stated"
    if t == "tariff_passthrough":
        return "Passthrough" if p.get("applies") else "Included"
    if t == "storage":
        if p.get("fee_per_month") is not None:
            return f"${float(p['fee_per_month']):,.0f}/mo"
        if p.get("fee_pct_per_month") is not None:
            return f"{float(p['fee_pct_per_month']):g}%/mo"
    if t == "cancellation":
        if p.get("fee_pct") is not None:
            return f"{float(p['fee_pct']):g}% fee"
    if t == "change_order_rates":
        if p.get("labor_rate_per_hour") is not None:
            return f"${float(p['labor_rate_per_hour']):,.0f}/hr"
    if t == "startup_commissioning":
        if p.get("included") is True:
            return "Included"
        if p.get("included") is False:
            if p.get("rate_per_day") is not None:
                return f"Excl (${float(p['rate_per_day']):,.0f}/d)"
            return "Excluded"
    return clause.note[:22] if clause.note else "Stated"


def _render_cell_detail_html(
    bid: BidTerms,
    clause: Clause,
    clause_exp: ClauseExposure | None,
) -> str:
    vendor = bid.vendor or bid.bid_id
    label = CLAUSE_LABELS.get(clause.type, clause.type)
    crit_tag = '<span class="tag tag-critical">CRITICAL</span>' if clause.critical else ""
    human_tag = '<span class="tag tag-warn">NEEDS HUMAN REVIEW</span>' if clause.needs_human else ""

    # Sources / verbatim quotes
    if clause.sources:
        quotes_blocks = []
        for s in clause.sources:
            loc = f"{_esc(s.doc_id)} · Page {s.page}" + (f", Line {s.line}" if s.line else "")
            match_meta = f"{s.match} match ({s.match_score * 100:.0f}%)"
            quotes_blocks.append(
                f"""<div class="quote-box">
  <div class="quote-meta"><span>{loc}</span><span class="mono">{_esc(match_meta)}</span></div>
  <blockquote>{_esc(s.quote)}</blockquote>
</div>"""
            )
        quotes_html = "".join(quotes_blocks)
    else:
        quotes_html = '<div class="muted-box">No verbatim source located (clause is silent or unverified).</div>'

    # Verified parameters
    if clause.params:
        param_rows = "".join(
            f"<tr><td class='mono'>{_esc(k)}</td><td class='mono'>{_esc(json.dumps(v) if isinstance(v, (list, dict)) else v)}</td></tr>"
            for k, v in clause.params.items()
        )
        params_html = f"<table class='mini-table'><thead><tr><th>Parameter</th><th>Verified Value</th></tr></thead><tbody>{param_rows}</tbody></table>"
    else:
        params_html = "<p class='muted'>No verified parameters extracted.</p>"

    # Dropped claims (trust rule audit trail)
    dropped_html = ""
    if clause.dropped_claims:
        items_li = "".join(f"<li>{_esc(dc)}</li>" for dc in clause.dropped_claims)
        dropped_html = f"<div class='dropped-box'><strong>Verification Audit (Dropped Claims):</strong><ul>{items_li}</ul></div>"

    # Exposure pricing + labelled inputs
    if clause_exp is not None:
        exp_badge = (
            '<span class="tag tag-silent">UNPRICED RISK ($0 ASSUMED)</span>'
            if clause_exp.unpriced
            else f"<span class='mono num'>P10 {_usd(clause_exp.usd_p10)} &nbsp;|&nbsp; <strong>P50 {_usd(clause_exp.usd_p50)}</strong> &nbsp;|&nbsp; P90 {_usd(clause_exp.usd_p90)}</span>"
        )
        if clause_exp.inputs:
            in_rows = []
            for inp in clause_exp.inputs:
                orig_cls = {
                    "document": "orig-doc",
                    "assumption": "orig-assump",
                    "forecast": "orig-forecast",
                }.get(inp.origin, "orig-assump")
                orig_label = {
                    "document": "FROM DOCUMENT",
                    "assumption": "ASSUMPTION",
                    "forecast": "FORECAST",
                }.get(inp.origin, inp.origin.upper())
                cite_s = ""
                if inp.source is not None:
                    cite_s = f"p.{inp.source.page}" + (f" L{inp.source.line}" if inp.source.line else "")
                val_s = json.dumps(inp.value) if isinstance(inp.value, (list, dict)) else str(inp.value)
                in_rows.append(
                    f"<tr><td class='mono'>{_esc(inp.name)}</td>"
                    f"<td class='mono'>{_esc(val_s)}</td>"
                    f"<td><span class='orig-pill {orig_cls}'>{orig_label}</span></td>"
                    f"<td class='mono muted'>{_esc(cite_s)}</td></tr>"
                )
            inputs_html = (
                "<table class='mini-table'><thead><tr><th>Input</th><th>Value</th><th>Origin</th><th>Citation</th></tr></thead>"
                f"<tbody>{''.join(in_rows)}</tbody></table>"
            )
        else:
            inputs_html = "<p class='muted'>No pricing inputs.</p>"

        exp_html = f"""
<div class="detail-col">
  <div class="detail-subhead">Exposure Pricing {exp_badge}</div>
  <div class="formula-box mono">{_esc(clause_exp.formula)}</div>
  {f'<p class="detail-note">{_esc(clause_exp.note)}</p>' if clause_exp.note else ''}
  {inputs_html}
</div>"""
    else:
        exp_html = """
<div class="detail-col">
  <div class="detail-subhead">Base Price Reference</div>
  <p class="muted">Base price anchors total risk-adjusted pricing (Adjusted = Base + Commercial Exposure).</p>
</div>"""

    return f"""
<div class="detail-card">
  <div class="detail-header">
    <div>
      <strong>{_esc(vendor)}</strong> <span class="muted">({_esc(bid.bid_id)})</span> &mdash; <strong>{_esc(label)}</strong>
      <span class="status-pill status-{clause.status}">{clause.status.upper()}</span>
      <span class="mono muted">Confidence {clause.confidence * 100:.0f}%</span>
      {crit_tag} {human_tag}
    </div>
    <button type="button" class="close-btn" onclick="closeDetail()">Close</button>
  </div>
  {f'<p class="detail-note">{_esc(clause.note)}</p>' if clause.note else ''}
  <div class="detail-grid">
    <div class="detail-col">
      <div class="detail-subhead">Verified Document Evidence</div>
      {quotes_html}
      <div class="detail-subhead" style="margin-top:12px;">Verified Parameters</div>
      {params_html}
      {dropped_html}
    </div>
    {exp_html}
  </div>
</div>"""


def render_report(review: PackageReview) -> str:
    """Render a single self-contained HTML report with inline CSS and vanilla JS."""
    ctx = review.context
    lvl = review.level
    run = review.run

    bids_by_id: dict[str, BidTerms] = {b.bid_id: b for b in review.bids}
    exps_by_id: dict[str, BidExposure] = {e.bid_id: e for e in review.exposures}
    ordered_ids: list[str] = [r.bid_id for r in lvl.ranking]

    # --- 1. Verdict Banner ---
    is_award = lvl.recommendation == "award"
    verdict_cls = "verdict-award" if is_award else "verdict-hold"
    verdict_badge = "RECOMMEND AWARD" if is_award else "HOLD — CLARIFICATION REQUIRED"
    if is_award and lvl.recommended_bid:
        rec_vendor = bids_by_id[lvl.recommended_bid].vendor or lvl.recommended_bid
        verdict_headline = f"Award to {rec_vendor}"
    elif lvl.ranking:
        top_v = bids_by_id[lvl.ranking[0].bid_id].vendor or lvl.ranking[0].bid_id
        verdict_headline = f"Hold Award (Current Risk-Adjusted #1: {top_v})"
    else:
        verdict_headline = "Hold Award — Insufficient Bid Data"

    paper_id = lvl.paper_lowest_bid
    paper_label = (
        f"{bids_by_id[paper_id].vendor or paper_id} ({_usd(exps_by_id[paper_id].base_price)})"
        if paper_id and paper_id in bids_by_id and paper_id in exps_by_id
        else "N/A"
    )
    best_row = lvl.ranking[0] if lvl.ranking else None
    adj_label = (
        f"{bids_by_id[best_row.bid_id].vendor or best_row.bid_id} ({_usd(best_row.adjusted_p50)} P50)"
        if best_row and best_row.bid_id in bids_by_id
        else "N/A"
    )
    flip_pill = (
        '<span class="flip-pill">RANKING FLIPPED FROM COVER SHEET</span>'
        if lvl.flipped
        else '<span class="same-pill">MATCHES COVER-SHEET LOWEST</span>'
    )
    reasons_li = "".join(f"<li>{_esc(r)}</li>" for r in lvl.reasons)

    # --- 2. Range Bar Chart & Ranking Table ---
    numeric_vals: list[float] = []
    for row in lvl.ranking:
        if row.base_price is not None:
            numeric_vals.append(row.base_price)
        if row.adjusted_p10 > 0:
            numeric_vals.append(row.adjusted_p10)
        if row.adjusted_p90 > 0:
            numeric_vals.append(row.adjusted_p90)

    if numeric_vals:
        raw_min = min(numeric_vals)
        raw_max = max(numeric_vals)
        span = max(raw_max - raw_min, raw_max * 0.15, 10000.0)
        # Choose nice rounded tick bounds
        pad_lo = max(0.0, raw_min - span * 0.12)
        pad_hi = raw_max + span * 0.10
        step_mag = 10 ** max(3, int(math.floor(math.log10((pad_hi - pad_lo) / 4.0))))
        scale_min = math.floor(pad_lo / step_mag) * step_mag
        scale_max = math.ceil(pad_hi / step_mag) * step_mag
        if scale_max <= scale_min:
            scale_max = scale_min + 100000.0
    else:
        scale_min, scale_max = 0.0, 1_000_000.0

    def _x_pct(val: float) -> float:
        return max(0.0, min(100.0, (val - scale_min) / (scale_max - scale_min) * 100.0))

    # Build 5 axis ticks
    ticks_html = []
    grid_lines_html = []
    for i in range(5):
        frac = i / 4.0
        tval = scale_min + frac * (scale_max - scale_min)
        pct_pos = frac * 100.0
        if tval >= 1_000_000:
            tlabel = f"${tval / 1_000_000:.2f}M"
        elif tval >= 1_000:
            tlabel = f"${tval / 1_000:.0f}k"
        else:
            tlabel = f"${tval:.0f}"
        align_cls = "tick-left" if i == 0 else ("tick-right" if i == 4 else "tick-mid")
        ticks_html.append(f'<span class="axis-tick {align_cls}" style="left:{pct_pos:.2f}%">{tlabel}</span>')
        grid_lines_html.append(f'<div class="grid-line" style="left:{pct_pos:.2f}%"></div>')

    ranking_rows_html = []
    for row in lvl.ranking:
        bid = bids_by_id[row.bid_id]
        exp = exps_by_id[row.bid_id]
        vendor = bid.vendor or row.bid_id
        tags = []
        if is_award and row.bid_id == lvl.recommended_bid:
            tags.append('<span class="tag tag-award">RECOMMENDED</span>')
        if row.bid_id == lvl.paper_lowest_bid:
            tags.append('<span class="tag tag-neutral">PAPER LOWEST</span>')
        if exp.unpriced_risks:
            tags.append(f'<span class="tag tag-silent">{len(exp.unpriced_risks)} UNPRICED</span>')

        if row.base_price is not None:
            bx = _x_pct(row.base_price)
            p10x = _x_pct(row.adjusted_p10)
            p50x = _x_pct(row.adjusted_p50)
            p90x = _x_pct(row.adjusted_p90)
            bar_w = max(0.6, p90x - p10x)
            conn_lo = min(bx, p10x)
            conn_w = max(0.0, p10x - bx)
            bar_cls = "range-bar-best" if row.rank == 1 else "range-bar"
            bar_visual = f"""
<div class="bar-track">
  {''.join(grid_lines_html)}
  {f'<div class="base-connector" style="left:{conn_lo:.2f}%;width:{conn_w:.2f}%"></div>' if conn_w > 0.2 else ''}
  <div class="{bar_cls}" style="left:{p10x:.2f}%;width:{bar_w:.2f}%" title="P10 {_usd(row.adjusted_p10)} to P90 {_usd(row.adjusted_p90)}"></div>
  <div class="p50-tick" style="left:{p50x:.2f}%" title="Adjusted P50: {_usd(row.adjusted_p50)}"></div>
  <div class="base-marker" style="left:{bx:.2f}%" title="Base Price: {_usd(row.base_price)}"></div>
</div>"""
        else:
            bar_visual = '<div class="bar-track"><span class="muted" style="font-size:12px;">Base price missing</span></div>'

        row_cls = "rank-row-best" if row.rank == 1 else ""
        ranking_rows_html.append(
            f"""<tr class="{row_cls}">
  <td class="num rank-num">#{row.rank}</td>
  <td>
    <div class="vendor-name">{_esc(vendor)}</div>
    <div class="bid-sub mono">{_esc(row.bid_id)} {' '.join(tags)}</div>
  </td>
  <td class="bar-cell">{bar_visual}</td>
  <td class="num">{_usd(row.base_price)}</td>
  <td class="num delta">{_usd_delta(exp.total_p50)}</td>
  <td class="num">{_usd(row.adjusted_p10)}</td>
  <td class="num p50-col">{_usd(row.adjusted_p50)}</td>
  <td class="num">{_usd(row.adjusted_p90)}</td>
</tr>"""
        )

    # --- 3. Commercial-Terms Matrix (13 types x bids) ---
    matrix_head_cols = "".join(
        f"<th><div class='th-vendor'>{_esc(bids_by_id[bid_id].vendor or bid_id)}</div>"
        f"<div class='th-sub mono'>#{idx} · {_esc(bid_id)}</div></th>"
        for idx, bid_id in enumerate(ordered_ids, start=1)
    )

    detail_payloads: dict[str, str] = {}
    matrix_rows_html = []
    for ctype in CLAUSE_TYPES:
        label = CLAUSE_LABELS.get(ctype, ctype)
        is_crit = ctype in CRITICAL_CLAUSE_TYPES
        crit_badge = '<span class="crit-dot" title="Critical commercial term">CRIT</span>' if is_crit else ""

        cells_html = []
        for bid_id in ordered_ids:
            bid = bids_by_id[bid_id]
            exp = exps_by_id[bid_id]
            clause = next((c for c in bid.clauses if c.type == ctype), None)
            if clause is None:
                cells_html.append("<td class='muted'>—</td>")
                continue

            clause_exp = next((it for it in exp.items if it.type == ctype), None)
            cell_key = f"{bid_id}__{ctype}"
            detail_payloads[cell_key] = _render_cell_detail_html(bid, clause, clause_exp)

            if ctype == "base_price":
                val_line = _usd(clause.params.get("total"))
            elif clause_exp is not None and clause_exp.unpriced:
                val_line = "Unpriced"
            elif clause_exp is not None and (clause_exp.usd_p50 > 0 or clause_exp.usd_p90 > 0):
                val_line = f"{_usd_delta(clause_exp.usd_p50)} <span class='cell-p90'>(P90 {_usd_delta(clause_exp.usd_p90)})</span>"
            else:
                val_line = "$0"

            summary = _short_param_summary(clause)
            flag_html = '<span class="review-dot" title="Requires human review">REVIEW</span>' if clause.needs_human else ""

            cells_html.append(
                f"""<td class="matrix-cell cell-{clause.status}" data-detail-key="{_esc(cell_key)}" data-row-type="{_esc(ctype)}" onclick="openDetail(this)">
  <div class="cell-top">
    <span class="status-pill status-{clause.status}">{clause.status.upper()}</span>
    <span class="cell-conf mono">{clause.confidence * 100:.0f}%</span>
    {flag_html}
  </div>
  <div class="cell-summary">{_esc(summary)}</div>
  <div class="cell-val num">{val_line}</div>
</td>"""
            )

        colspan = len(ordered_ids) + 1
        matrix_rows_html.append(
            f"""<tr data-clause-row="{_esc(ctype)}">
  <th class="row-label">{_esc(label)} {crit_badge}</th>
  {''.join(cells_html)}
</tr>
<tr class="detail-row" id="detail-row-{_esc(ctype)}" style="display:none;">
  <td colspan="{colspan}" id="detail-slot-{_esc(ctype)}"></td>
</tr>"""
        )

    # --- 4. Lead-Time Forecast Panel ---
    lt_rows_html = []
    lt_drivers_seen: list[str] = []
    lt_sources_seen: list[str] = []
    for bid_id in ordered_ids:
        bid = bids_by_id[bid_id]
        exp = exps_by_id[bid_id]
        lt = exp.lead_time
        vendor = bid.vendor or bid_id
        if lt is None:
            lt_rows_html.append(f"<tr><td>{_esc(vendor)}</td><td colspan='7' class='muted'>No lead-time forecast</td></tr>")
            continue
        q_str = (
            f"{lt.quoted_weeks[0]}–{lt.quoted_weeks[1]}w"
            if lt.quoted_weeks and lt.quoted_weeks[0] != lt.quoted_weeks[1]
            else (f"{lt.quoted_weeks[0]}w" if lt.quoted_weeks else "Silent (class dist.)")
        )
        cov_str = f"{lt.coverage_heldout * 100:.0f}%" if lt.coverage_heldout is not None else "N/A"
        lt_clause = next((c for c in bid.clauses if c.type == "lead_time"), None)
        basis_str = str(lt_clause.params.get("basis") or "—") if lt_clause else "—"
        lt_rows_html.append(
            f"""<tr>
  <td><strong>{_esc(vendor)}</strong><div class="muted mono" style="font-size:11px;">{_esc(bid_id)}</div></td>
  <td class="num">{_esc(q_str)}</td>
  <td>{_esc(basis_str)}</td>
  <td class="num">{lt.p10_weeks:.1f}w</td>
  <td class="num"><strong>{lt.p50_weeks:.1f}w</strong></td>
  <td class="num">{lt.p90_weeks:.1f}w</td>
  <td class="mono">{lt.ship_date_p10.isoformat()} &rarr; <strong>{lt.ship_date_p50.isoformat()}</strong> &rarr; {lt.ship_date_p90.isoformat()}</td>
  <td class="mono">{_esc(lt.method)} (n={lt.n_history}, cov={cov_str})</td>
</tr>"""
        )
        for d in lt.drivers:
            if d not in lt_drivers_seen:
                lt_drivers_seen.append(d)
        for s in lt.sources:
            if s not in lt_sources_seen:
                lt_sources_seen.append(s)

    lt_notes_html = "".join(f"<li>{_esc(d)}</li>" for d in lt_drivers_seen)
    lt_src_str = ", ".join(lt_sources_seen) if lt_sources_seen else "None"

    # --- 5. Clarification Drafts ---
    if lvl.clarifications:
        clar_cards = []
        for idx, cl in enumerate(lvl.clarifications, start=1):
            vendor = bids_by_id[cl.bid_id].vendor if cl.bid_id in bids_by_id else cl.bid_id
            vendor = vendor or cl.bid_id
            label = CLAUSE_LABELS.get(cl.clause_type, cl.clause_type)
            src_html = ""
            if cl.source is not None:
                loc = f"{cl.source.doc_id}, p. {cl.source.page}" + (f", line {cl.source.line}" if cl.source.line else "")
                src_html = (
                    f"<div class='clar-source'><span class='mono'>{_esc(loc)}</span>: "
                    f"&ldquo;{_esc(cl.source.quote)}&rdquo;</div>"
                )
            clar_cards.append(
                f"""<div class="clar-card">
  <div class="clar-head">
    <div><strong>{_esc(vendor)}</strong> <span class="muted mono">({_esc(cl.bid_id)})</span> &mdash; <span class="tag tag-neutral">{_esc(label)}</span></div>
    <button type="button" class="copy-btn" onclick="copyClar('clar-body-{idx}', this)">Copy Draft</button>
  </div>
  <div class="clar-why"><strong>Trigger:</strong> {_esc(cl.why)}</div>
  {src_html}
  <div class="clar-body" id="clar-body-{idx}">{_esc(cl.question)}</div>
</div>"""
            )
        clarifications_html = "".join(clar_cards)
    else:
        clarifications_html = '<div class="muted-box">No critical clarifications required.</div>'

    # --- 6. Project Context & Assumptions Table ---
    ctx_keys = [
        ("package_id", "Package ID"),
        ("project", "Project"),
        ("equipment_class", "Equipment Class"),
        ("currency", "Currency"),
        ("quote_date", "Quote Date"),
        ("expected_award_date", "Expected Award Date"),
        ("award_date_latest", "Latest Award Date"),
        ("need_on_site_date", "Need-on-Site Date"),
        ("energization_date", "Energization Date"),
        ("delay_cost_per_week", "Delay Cost / Week"),
    ]
    ctx_rows = []
    for k, lbl in ctx_keys:
        v = ctx.get(k)
        if k == "delay_cost_per_week" and v is not None:
            v_str = _usd(float(v))
        else:
            v_str = str(v) if v is not None else "—"
        ctx_rows.append(f"<tr><td>{_esc(lbl)}</td><td class='mono'>{_esc(v_str)}</td></tr>")

    assump_rows = []
    for k, v in (ctx.get("assumptions") or {}).items():
        v_str = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
        assump_rows.append(
            f"<tr><td class='mono'>{_esc(k)}</td><td class='mono'>{_esc(v_str)}</td>"
            f"<td><span class='orig-pill orig-assump'>ASSUMPTION</span></td></tr>"
        )

    # Escape detail JSON safely for embedding inside <script>
    detail_json = json.dumps(detail_payloads, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fine Print — {_esc(review.package_id)} Commercial Review</title>
<style>
  :root {{
    --bg: #ffffff;
    --surface: #f8fafc;
    --border: #e2e8f0;
    --border-strong: #cbd5e1;
    --ink: #0f172a;
    --ink-2: #334155;
    --muted: #64748b;
    --accent: #1d4ed8;
    --accent-soft: #dbeafe;
    --ok-ink: #166534;
    --ok-bg: #dcfce7;
    --warn-ink: #92400e;
    --warn-bg: #fef3c7;
    --bad-ink: #991b1b;
    --bad-bg: #fee2e2;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    font-size: 14px;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }}
  .page {{
    max-width: 1360px;
    margin: 0 auto;
    padding: 28px 32px 56px;
  }}
  .mono {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 12px;
  }}
  .num {{
    font-variant-numeric: tabular-nums;
    text-align: right;
    white-space: nowrap;
  }}
  .muted {{ color: var(--muted); }}

  /* Header */
  .topbar {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    border-bottom: 1px solid var(--border);
    padding-bottom: 14px;
    margin-bottom: 22px;
  }}
  .brand {{
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--accent);
  }}
  .pkg-title {{
    font-size: 22px;
    font-weight: 700;
    margin: 2px 0 0;
    color: var(--ink);
  }}
  .topbar-meta {{
    font-size: 12px;
    color: var(--muted);
    text-align: right;
  }}

  /* Hero Verdict Banner */
  .verdict {{
    border: 1px solid var(--border-strong);
    border-left-width: 5px;
    border-radius: 6px;
    padding: 20px 24px;
    margin-bottom: 28px;
    background: var(--surface);
  }}
  .verdict-award {{ border-left-color: var(--ok-ink); }}
  .verdict-hold {{ border-left-color: var(--warn-ink); }}
  .verdict-top {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 24px;
    flex-wrap: wrap;
  }}
  .verdict-badge {{
    display: inline-block;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.06em;
    padding: 3px 9px;
    border-radius: 3px;
    margin-bottom: 8px;
  }}
  .verdict-award .verdict-badge {{ background: var(--ok-bg); color: var(--ok-ink); }}
  .verdict-hold .verdict-badge {{ background: var(--warn-bg); color: var(--warn-ink); }}
  .verdict h1 {{
    margin: 0;
    font-size: 24px;
    font-weight: 700;
    letter-spacing: -0.01em;
  }}
  .verdict-compare {{
    display: flex;
    gap: 16px;
    align-items: stretch;
  }}
  .cmp-box {{
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 10px 14px;
    min-width: 220px;
  }}
  .cmp-label {{
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }}
  .cmp-val {{
    font-size: 14px;
    font-weight: 600;
    margin-top: 3px;
    font-variant-numeric: tabular-nums;
  }}
  .flip-pill {{
    display: inline-block;
    margin-left: 8px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.04em;
    padding: 3px 8px;
    border-radius: 3px;
    background: var(--accent-soft);
    color: var(--accent);
    vertical-align: middle;
  }}
  .same-pill {{
    display: inline-block;
    margin-left: 8px;
    font-size: 11px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 3px;
    background: var(--border);
    color: var(--ink-2);
    vertical-align: middle;
  }}
  .verdict-reasons {{
    margin: 14px 0 0;
    padding-left: 18px;
    color: var(--ink-2);
  }}
  .verdict-reasons li {{ margin: 4px 0; }}

  /* Section Headings */
  section {{ margin-bottom: 34px; }}
  h2 {{
    font-size: 15px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--ink);
    border-bottom: 1px solid var(--border);
    padding-bottom: 8px;
    margin: 0 0 14px;
    display: flex;
    justify-content: space-between;
    align-items: baseline;
  }}
  h2 .h2-sub {{
    font-size: 12px;
    font-weight: 400;
    text-transform: none;
    letter-spacing: 0;
    color: var(--muted);
  }}

  /* Tables */
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }}
  th, td {{
    padding: 10px 10px;
    border-bottom: 1px solid var(--border);
    vertical-align: middle;
    text-align: left;
  }}
  thead th {{
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    background: var(--surface);
    border-top: 1px solid var(--border);
  }}

  /* Range Bar Hero Chart */
  .legend {{
    display: flex;
    gap: 20px;
    align-items: center;
    font-size: 12px;
    color: var(--ink-2);
    margin-bottom: 10px;
  }}
  .legend-item {{ display: inline-flex; align-items: center; gap: 6px; }}
  .lg-base {{
    width: 9px; height: 9px;
    border: 2px solid var(--ink);
    background: var(--bg);
    transform: rotate(45deg);
    display: inline-block;
  }}
  .lg-range {{
    width: 24px; height: 10px;
    background: var(--accent-soft);
    border: 1.5px solid var(--accent);
    border-radius: 2px;
    display: inline-block;
  }}
  .lg-p50 {{
    width: 3px; height: 14px;
    background: var(--accent);
    display: inline-block;
  }}
  .axis-header {{
    position: relative;
    height: 18px;
    min-width: 360px;
  }}
  .axis-tick {{
    position: absolute;
    top: 0;
    font-size: 11px;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    font-weight: 500;
  }}
  .tick-left {{ transform: translateX(0); }}
  .tick-mid {{ transform: translateX(-50%); }}
  .tick-right {{ transform: translateX(-100%); }}
  .bar-cell {{ width: 38%; min-width: 360px; padding: 10px 14px; }}
  .bar-track {{
    position: relative;
    height: 28px;
    width: 100%;
    background: #f8fafc;
    border: 1px solid var(--border);
    border-radius: 3px;
  }}
  .grid-line {{
    position: absolute;
    top: 0; bottom: 0;
    width: 1px;
    background: var(--border);
  }}
  .base-connector {{
    position: absolute;
    top: 50%;
    height: 1px;
    border-top: 1px dashed var(--border-strong);
  }}
  .range-bar, .range-bar-best {{
    position: absolute;
    top: 6px;
    height: 14px;
    background: var(--accent-soft);
    border: 1.5px solid var(--accent);
    border-radius: 2px;
  }}
  .range-bar-best {{
    background: #bfdbfe;
    border-width: 2px;
  }}
  .p50-tick {{
    position: absolute;
    top: 3px;
    height: 20px;
    width: 3px;
    background: var(--accent);
    transform: translateX(-1.5px);
    border-radius: 1px;
  }}
  .base-marker {{
    position: absolute;
    top: 9px;
    width: 9px;
    height: 9px;
    background: var(--bg);
    border: 2px solid var(--ink);
    transform: translateX(-4.5px) rotate(45deg);
    z-index: 2;
  }}
  .rank-row-best td {{ background: #f8fafc; }}
  .rank-num {{ font-weight: 700; color: var(--ink); width: 44px; }}
  .vendor-name {{ font-weight: 600; color: var(--ink); }}
  .bid-sub {{ font-size: 11px; color: var(--muted); margin-top: 2px; }}
  .p50-col {{ font-weight: 700; color: var(--ink); }}
  .delta {{ color: var(--ink-2); }}

  /* Tags & Pills */
  .tag {{
    display: inline-block;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.04em;
    padding: 1px 5px;
    border-radius: 3px;
    vertical-align: middle;
  }}
  .tag-award {{ background: var(--ok-bg); color: var(--ok-ink); }}
  .tag-neutral {{ background: var(--border); color: var(--ink-2); }}
  .tag-critical {{ background: var(--accent-soft); color: var(--accent); }}
  .tag-warn {{ background: var(--warn-bg); color: var(--warn-ink); }}
  .tag-silent {{ background: var(--bad-bg); color: var(--bad-ink); }}

  /* Clause Matrix */
  .matrix-table th.row-label {{
    width: 200px;
    font-weight: 600;
    background: var(--bg);
    color: var(--ink);
    border-right: 1px solid var(--border);
  }}
  .th-vendor {{ font-size: 12px; color: var(--ink); text-transform: none; letter-spacing: 0; }}
  .th-sub {{ font-size: 11px; color: var(--muted); font-weight: 400; text-transform: none; }}
  .crit-dot {{
    display: inline-block;
    font-size: 9px;
    font-weight: 700;
    color: var(--accent);
    border: 1px solid var(--accent);
    padding: 0 4px;
    border-radius: 2px;
    margin-left: 5px;
    vertical-align: middle;
  }}
  .review-dot {{
    display: inline-block;
    font-size: 9px;
    font-weight: 700;
    background: var(--warn-bg);
    color: var(--warn-ink);
    padding: 1px 4px;
    border-radius: 2px;
    margin-left: 4px;
  }}
  .matrix-cell {{
    cursor: pointer;
    border-right: 1px solid var(--border);
    vertical-align: top;
    transition: background-color 0.1s ease;
  }}
  .matrix-cell:hover {{ background: #f1f5f9; }}
  .matrix-cell.active-cell {{
    outline: 2px solid var(--accent);
    outline-offset: -2px;
    background: #eff6ff;
  }}
  .cell-top {{ display: flex; align-items: center; gap: 6px; margin-bottom: 4px; }}
  .status-pill {{
    display: inline-block;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.03em;
    padding: 1px 5px;
    border-radius: 3px;
  }}
  .status-present {{ background: var(--ok-bg); color: var(--ok-ink); }}
  .status-ambiguous {{ background: var(--warn-bg); color: var(--warn-ink); }}
  .status-silent {{ background: var(--bad-bg); color: var(--bad-ink); }}
  .cell-conf {{ font-size: 11px; color: var(--muted); }}
  .cell-summary {{ font-size: 12px; color: var(--ink); font-weight: 500; }}
  .cell-val {{ font-size: 12px; color: var(--ink-2); text-align: left; margin-top: 2px; }}
  .cell-p90 {{ font-size: 11px; color: var(--muted); }}

  /* Expanded Detail Drawer */
  .detail-row td {{
    background: var(--surface);
    padding: 16px 18px;
    border-bottom: 2px solid var(--accent);
  }}
  .detail-card {{
    background: var(--bg);
    border: 1px solid var(--border-strong);
    border-radius: 6px;
    padding: 16px 18px;
  }}
  .detail-header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 10px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 12px;
    gap: 12px;
  }}
  .detail-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 20px;
  }}
  .detail-subhead {{
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    margin-bottom: 8px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }}
  .detail-note {{ font-size: 13px; color: var(--ink-2); margin: 0 0 10px; }}
  .quote-box {{
    border: 1px solid var(--border);
    border-left: 3px solid var(--accent);
    background: var(--surface);
    border-radius: 4px;
    padding: 8px 12px;
    margin-bottom: 8px;
  }}
  .quote-meta {{
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: var(--muted);
    margin-bottom: 4px;
  }}
  .quote-box blockquote {{
    margin: 0;
    font-size: 12.5px;
    color: var(--ink);
    white-space: pre-wrap;
  }}
  .formula-box {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 8px 10px;
    margin-bottom: 10px;
    color: var(--ink);
    word-break: break-word;
  }}
  .mini-table th, .mini-table td {{
    padding: 5px 8px;
    font-size: 12px;
  }}
  .orig-pill {{
    display: inline-block;
    font-size: 10px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 3px;
  }}
  .orig-doc {{ background: var(--ok-bg); color: var(--ok-ink); }}
  .orig-assump {{ background: var(--warn-bg); color: var(--warn-ink); }}
  .orig-forecast {{ background: var(--accent-soft); color: var(--accent); }}
  .dropped-box {{
    margin-top: 10px;
    padding: 8px 10px;
    background: var(--bad-bg);
    color: var(--bad-ink);
    border-radius: 4px;
    font-size: 12px;
  }}
  .dropped-box ul {{ margin: 4px 0 0; padding-left: 18px; }}
  .muted-box {{
    padding: 10px 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    color: var(--muted);
    font-size: 13px;
  }}
  .close-btn, .copy-btn {{
    background: var(--bg);
    border: 1px solid var(--border-strong);
    color: var(--ink);
    font-size: 12px;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 4px;
    cursor: pointer;
  }}
  .close-btn:hover, .copy-btn:hover {{ background: var(--surface); }}

  /* Clarifications */
  .clar-card {{
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 14px 16px;
    margin-bottom: 12px;
    background: var(--bg);
  }}
  .clar-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 6px;
  }}
  .clar-why {{ font-size: 12.5px; color: var(--ink-2); margin-bottom: 6px; }}
  .clar-source {{
    font-size: 12px;
    color: var(--muted);
    background: var(--surface);
    border-left: 2px solid var(--border-strong);
    padding: 5px 10px;
    margin-bottom: 8px;
  }}
  .clar-body {{
    font-size: 13px;
    color: var(--ink);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 10px 12px;
  }}

  /* Two-column assumptions layout */
  .two-col {{
    display: grid;
    grid-template-columns: 1fr 1.3fr;
    gap: 24px;
  }}
  .drivers-list {{
    margin: 10px 0 0;
    padding-left: 18px;
    font-size: 12.5px;
    color: var(--ink-2);
  }}
  .drivers-list li {{ margin: 3px 0; }}

  /* Footer */
  .run-footer {{
    border-top: 1px solid var(--border);
    padding-top: 14px;
    margin-top: 24px;
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
    font-size: 12px;
    color: var(--muted);
  }}

  @media (max-width: 980px) {{
    .detail-grid, .two-col {{ grid-template-columns: 1fr; }}
  }}
  @media print {{
    .page {{ padding: 0; max-width: none; }}
    .close-btn, .copy-btn {{ display: none; }}
    .verdict {{ break-inside: avoid; }}
    .clar-card {{ break-inside: avoid; }}
  }}
</style>
</head>
<body>
<div class="page">
  <header class="topbar">
    <div>
      <div class="brand">Fine Print · Commercial Terms Risk Review</div>
      <div class="pkg-title">{_esc(review.package_id)} — {_esc(ctx.get('project', ''))}</div>
    </div>
    <div class="topbar-meta">
      <div>Equipment Class: <strong>{_esc(str(ctx.get('equipment_class', '')).upper())}</strong> · Currency: <strong>{_esc(ctx.get('currency', 'USD'))}</strong></div>
      <div>Quote Date: {_esc(ctx.get('quote_date', '—'))} · Expected Award: {_esc(ctx.get('expected_award_date', '—'))} · Need on Site: {_esc(ctx.get('need_on_site_date', '—'))}</div>
    </div>
  </header>

  <section class="verdict {verdict_cls}">
    <div class="verdict-top">
      <div>
        <div class="verdict-badge">{verdict_badge}</div>
        <h1>{_esc(verdict_headline)} {flip_pill}</h1>
      </div>
      <div class="verdict-compare">
        <div class="cmp-box">
          <div class="cmp-label">Paper-Lowest (Cover Sheet)</div>
          <div class="cmp-val">{_esc(paper_label)}</div>
        </div>
        <div class="cmp-box">
          <div class="cmp-label">Risk-Adjusted #1 (P50)</div>
          <div class="cmp-val">{_esc(adj_label)}</div>
        </div>
      </div>
    </div>
    <ul class="verdict-reasons">{reasons_li}</ul>
  </section>

  <section>
    <h2>
      Risk-Adjusted Bid Ranking
      <span class="h2-sub">Base price + seeded Monte Carlo commercial exposure (N=4,000)</span>
    </h2>
    <div class="legend">
      <span class="legend-item"><span class="lg-base"></span> Base Price (Cover Sheet)</span>
      <span class="legend-item"><span class="lg-range"></span> Risk-Adjusted P10–P90 Range</span>
      <span class="legend-item"><span class="lg-p50"></span> Risk-Adjusted P50 Median</span>
    </div>
    <table>
      <thead>
        <tr>
          <th>Rank</th>
          <th>Vendor / Bid</th>
          <th class="bar-cell" style="padding-top:6px;padding-bottom:6px;">
            <div class="axis-header">{''.join(ticks_html)}</div>
          </th>
          <th class="num">Base Price</th>
          <th class="num">Exposure P50</th>
          <th class="num">Adj. P10</th>
          <th class="num">Adj. P50</th>
          <th class="num">Adj. P90</th>
        </tr>
      </thead>
      <tbody>
        {''.join(ranking_rows_html)}
      </tbody>
    </table>
  </section>

  <section>
    <h2>
      Commercial-Terms Matrix
      <span class="h2-sub">Click any cell to inspect verbatim quote, page citation, verified params, and exposure formula</span>
    </h2>
    <table class="matrix-table">
      <thead>
        <tr>
          <th>Clause Type</th>
          {matrix_head_cols}
        </tr>
      </thead>
      <tbody>
        {''.join(matrix_rows_html)}
      </tbody>
    </table>
  </section>

  <section>
    <h2>
      Lead-Time Forecast
      <span class="h2-sub">Feeds escalation duration, LD delay risk, warranty erosion, and deposit financing</span>
    </h2>
    <table>
      <thead>
        <tr>
          <th>Vendor</th>
          <th class="num">Quoted</th>
          <th>Basis</th>
          <th class="num">P10</th>
          <th class="num">P50</th>
          <th class="num">P90</th>
          <th>Ship Date (P10 &rarr; P50 &rarr; P90)</th>
          <th>Calibration / Method</th>
        </tr>
      </thead>
      <tbody>
        {''.join(lt_rows_html)}
      </tbody>
    </table>
    <ul class="drivers-list">
      {lt_notes_html}
      <li><strong>Data source:</strong> {_esc(lt_src_str)}</li>
    </ul>
  </section>

  <section>
    <h2>
      Clarification Email Drafts
      <span class="h2-sub">Deterministic drafts for silent/ambiguous critical terms, uncapped escalation, and excluded LDs — never sent automatically</span>
    </h2>
    {clarifications_html}
  </section>

  <section>
    <h2>
      Project Context &amp; Editable Assumptions
      <span class="h2-sub">Every assumption below is explicitly separated from document-cited facts</span>
    </h2>
    <div class="two-col">
      <div>
        <table>
          <thead><tr><th>Project Parameter</th><th>Value</th></tr></thead>
          <tbody>{''.join(ctx_rows)}</tbody>
        </table>
      </div>
      <div>
        <table>
          <thead><tr><th>Assumption Key</th><th>Value</th><th>Origin</th></tr></thead>
          <tbody>{''.join(assump_rows)}</tbody>
        </table>
      </div>
    </div>
  </section>

  <footer class="run-footer">
    <div class="mono">
      Model: {_esc(run.get('model', '—'))} ·
      Model cost: ${float(run.get('cost_usd', 0.0)):.4f} · Model latency: {float(run.get('llm_latency_s', 0.0)):.1f}s
      {'(live run, replayed from cache) ' if run.get('bids_cached', 0) else ''}·
      Wall time: {float(run.get('latency_s', 0.0)):.2f}s ·
      Cached Bids: {run.get('bids_cached', 0)}/{run.get('bids_total', len(review.bids))}
    </div>
    <div>
      Generated {_esc(run.get('finished_at', ''))} · All vendors and historical data in demo packages are synthetic.
    </div>
  </footer>
</div>

<script>
const CELL_DETAILS = {detail_json};
let activeCell = null;
let activeRowType = null;

function closeDetail() {{
  if (activeRowType) {{
    const r = document.getElementById('detail-row-' + activeRowType);
    if (r) r.style.display = 'none';
  }}
  if (activeCell) {{
    activeCell.classList.remove('active-cell');
  }}
  activeCell = null;
  activeRowType = null;
}}

function openDetail(cellEl) {{
  const key = cellEl.getAttribute('data-detail-key');
  const rowType = cellEl.getAttribute('data-row-type');
  if (activeCell === cellEl) {{
    closeDetail();
    return;
  }}
  closeDetail();
  const slot = document.getElementById('detail-slot-' + rowType);
  const row = document.getElementById('detail-row-' + rowType);
  if (slot && row && CELL_DETAILS[key]) {{
    slot.innerHTML = CELL_DETAILS[key];
    row.style.display = 'table-row';
    cellEl.classList.add('active-cell');
    activeCell = cellEl;
    activeRowType = rowType;
  }}
}}

function copyClar(elId, btn) {{
  const el = document.getElementById(elId);
  if (!el || !navigator.clipboard) return;
  navigator.clipboard.writeText(el.innerText).then(() => {{
    const orig = btn.innerText;
    btn.innerText = 'Copied';
    setTimeout(() => {{ btn.innerText = orig; }}, 1500);
  }});
}}
</script>
</body>
</html>
"""
