"""Self-contained, print-friendly HTML report generator for Fine Print."""

from __future__ import annotations

import html
import json
import math
import re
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
    ScopeCell,
    ScopeGap,
    ScopeLevel,
    scope_category_label,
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
    crit_tag = '<span class="tag tag-critical">Critical</span>' if clause.critical else ""
    human_tag = '<span class="tag tag-warn">Needs human review</span>' if clause.needs_human else ""

    # Sources / verbatim quotes
    if clause.sources:
        quotes_blocks = []
        for s in clause.sources:
            loc = f"{_esc(s.doc_id)}, page {s.page}" + (f", line {s.line}" if s.line else "")
            match_meta = f"{s.match} match, {s.match_score * 100:.0f}%"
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
        params_html = f"<table class='mini-table'><thead><tr><th>Parameter</th><th>Verified value</th></tr></thead><tbody>{param_rows}</tbody></table>"
    else:
        params_html = "<p class='muted'>No verified parameters extracted.</p>"

    # Dropped claims (trust rule audit trail)
    dropped_html = ""
    if clause.dropped_claims:
        items_li = "".join(f"<li>{_esc(dc)}</li>" for dc in clause.dropped_claims)
        dropped_html = f"<div class='dropped-box'><strong>Dropped by the verifier:</strong><ul>{items_li}</ul></div>"

    # Exposure pricing + labelled inputs
    if clause_exp is not None:
        exp_badge = (
            '<span class="tag tag-silent">Unpriced risk ($0 assumed)</span>'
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
                    "document": "Document",
                    "assumption": "Assumption",
                    "forecast": "Forecast",
                }.get(inp.origin, inp.origin.capitalize())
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
  <div class="detail-subhead">Exposure {exp_badge}</div>
  <div class="formula-box mono">{_esc(clause_exp.formula)}</div>
  {f'<p class="detail-note">{_esc(clause_exp.note)}</p>' if clause_exp.note else ''}
  {inputs_html}
</div>"""
    else:
        exp_html = """
<div class="detail-col">
  <div class="detail-subhead">Base price reference</div>
  <p class="muted">Base price anchors total risk-adjusted pricing (Adjusted = Base + Commercial Exposure).</p>
</div>"""

    return f"""
<div class="detail-card">
  <div class="detail-header">
    <div>
      <strong>{_esc(vendor)}</strong> <span class="muted">({_esc(bid.bid_id)})</span> &mdash; <strong>{_esc(label)}</strong>
      <span class="status-pill status-{clause.status}">{clause.status.capitalize()}</span>
      <span class="muted">confidence {clause.confidence * 100:.0f}%</span>
      {crit_tag} {human_tag}
    </div>
    <button type="button" class="close-btn" onclick="closeDetail()">Close evidence</button>
  </div>
  {f'<p class="detail-note">{_esc(clause.note)}</p>' if clause.note else ''}
  <div class="detail-grid">
    <div class="detail-col">
      <div class="detail-subhead">Evidence from the document</div>
      {quotes_html}
      <div class="detail-subhead" style="margin-top:16px;">Verified parameters</div>
      {params_html}
      {dropped_html}
    </div>
    {exp_html}
  </div>
</div>"""


_SCOPE_STATUS_DISPLAY: dict[str, tuple[str, str, str]] = {
    # status -> (label, pill_class, cell_class)
    "included": ("Included", "status-present", ""),
    "allowance": ("Allowance", "status-present", ""),
    "excluded": ("Excluded", "status-silent", "cell-silent"),
    "by_others": ("By others", "status-ambiguous", "cell-ambiguous"),
    "optional": ("Optional", "status-ambiguous", "cell-ambiguous"),
    "qualified": ("Qualified", "status-ambiguous", "cell-ambiguous"),
    "not_mentioned": ("Not mentioned", "muted", ""),
}


def _scope_dom_id(category: str) -> str:
    return "scope-" + re.sub(r"[^a-z0-9_-]+", "-", category.lower()).strip("-")


def _render_scope_cell_detail_html(
    bid: BidTerms,
    category: str,
    cell: ScopeCell,
    gap: ScopeGap | None,
) -> str:
    vendor = bid.vendor or bid.bid_id
    cat_label = scope_category_label(category)
    st_label, pill_cls, _ = _SCOPE_STATUS_DISPLAY.get(cell.status, (cell.status, "muted", ""))
    item = cell.item

    if item is not None and item.sources:
        quotes_blocks = []
        for s in item.sources:
            loc = f"{_esc(s.doc_id)}, page {s.page}" + (f", line {s.line}" if s.line else "")
            match_meta = f"{s.match} match, {s.match_score * 100:.0f}%"
            quotes_blocks.append(
                f"""<div class="quote-box">
  <div class="quote-meta"><span>{loc}</span><span class="mono">{_esc(match_meta)}</span></div>
  <blockquote>{_esc(s.quote)}</blockquote>
</div>"""
            )
        quotes_html = "".join(quotes_blocks)
    else:
        quotes_html = '<div class="muted-box">Not mentioned in this quotation.</div>'

    price_meta = ""
    if item is not None and item.price is not None:
        basis_s = f" ({_esc(item.price_basis)})" if item.price_basis else ""
        price_meta = f"<p class='detail-note'><strong>Itemized price:</strong> <span class='mono'>{_usd(item.price)}</span>{basis_s}</p>"

    conf_html = f'<span class="muted">confidence {item.confidence * 100:.0f}%</span>' if item is not None else ""
    vendor_phrase_html = (
        f"<p class='detail-note'><strong>Vendor wording:</strong> {_esc(item.label)}</p>"
        if item is not None and item.label
        else ""
    )
    note_html = f"<p class='detail-note'>{_esc(item.note)}</p>" if (item is not None and item.note) else ""

    if gap is not None:
        if gap.priced and gap.usd_mid is not None:
            gap_badge = (
                f"<span class='mono num'>Low {_usd(gap.usd_low)} &nbsp;|&nbsp; "
                f"<strong>Mid {_usd(gap.usd_mid)}</strong> &nbsp;|&nbsp; High {_usd(gap.usd_high)}</span>"
            )
        elif gap.overlaps_term:
            gap_badge = f'<span class="tag tag-neutral">Covered by commercial terms ({_esc(gap.overlaps_term)})</span>'
        else:
            gap_badge = '<span class="tag tag-silent">Unpriced gap ($0 assumed)</span>'

        peer_html = ""
        if gap.peer_sources:
            peer_rows = "".join(
                f"<tr><td class='mono'>{_esc(ps.doc_id)}</td><td class='mono'>p.{ps.page}"
                + (f" L{ps.line}" if ps.line else "")
                + f"</td><td>{_esc(ps.quote[:140])}</td></tr>"
                for ps in gap.peer_sources
            )
            peer_html = (
                "<table class='mini-table'><thead><tr><th>Peer doc</th><th>Location</th><th>Quote</th></tr></thead>"
                f"<tbody>{peer_rows}</tbody></table>"
            )
        gap_col = f"""
<div class="detail-col">
  <div class="detail-subhead">Scope gap pricing {gap_badge}</div>
  <div class="formula-box mono">{_esc(gap.basis)}</div>
  {peer_html or '<p class="muted">No peer itemized prices cited.</p>'}
</div>"""
    else:
        gap_col = """
<div class="detail-col">
  <div class="detail-subhead">Scope leveling status</div>
  <p class="muted">No scope gap adjustment applied for this bid on this category.</p>
</div>"""

    return f"""
<div class="detail-card">
  <div class="detail-header">
    <div>
      <strong>{_esc(vendor)}</strong> <span class="muted">({_esc(bid.bid_id)})</span> &mdash; <strong>{_esc(cat_label)}</strong>
      <span class="status-pill {pill_cls}">{_esc(st_label)}</span>
      {conf_html}
    </div>
    <button type="button" class="close-btn" onclick="closeDetail()">Close evidence</button>
  </div>
  {vendor_phrase_html}
  {price_meta}
  {note_html}
  <div class="detail-grid">
    <div class="detail-col">
      <div class="detail-subhead">Evidence from the document</div>
      {quotes_html}
    </div>
    {gap_col}
  </div>
</div>"""


def _render_scope_section_html(
    scope: ScopeLevel,
    ordered_ids: list[str],
    bids_by_id: dict[str, BidTerms],
    matrix_head_cols: str,
    detail_payloads: dict[str, str],
) -> str:
    """Render the Scope leveling section reusing the report's existing CSS classes and variables."""
    gap_lookup: dict[tuple[str, str], ScopeGap] = {(g.bid_id, g.category): g for g in scope.gaps}
    colspan = len(ordered_ids) + 1

    scope_rows_html: list[str] = []
    common_exclusions: list[str] = []

    for cat in scope.categories:
        cat_label = scope_category_label(cat)
        row_cells = scope.matrix.get(cat, [])
        cell_by_bid = {c.bid_id: c for c in row_cells}

        # Check common exclusion: no bid includes/allows it, and every bid that mentions it excludes / assigns by_others
        statuses = [cell_by_bid[bid_id].status for bid_id in ordered_ids if bid_id in cell_by_bid]
        has_included = any(st in {"included", "allowance"} for st in statuses)
        mentioned_statuses = [st for st in statuses if st != "not_mentioned"]
        if (not has_included) and mentioned_statuses and all(st in {"excluded", "by_others"} for st in mentioned_statuses):
            common_exclusions.append(cat_label)

        dom_row_id = _scope_dom_id(cat)
        cells_html: list[str] = []
        for bid_id in ordered_ids:
            bid = bids_by_id[bid_id]
            cell = cell_by_bid.get(bid_id) or ScopeCell(bid_id=bid_id, status="not_mentioned", item=None)
            gap = gap_lookup.get((bid_id, cat))
            st_label, pill_cls, cell_cls = _SCOPE_STATUS_DISPLAY.get(cell.status, (cell.status, "muted", ""))

            cell_key = f"scope__{bid_id}__{cat}"
            detail_payloads[cell_key] = _render_scope_cell_detail_html(bid, cat, cell, gap)

            item = cell.item
            conf_s = f"{item.confidence * 100:.0f}%" if item is not None else "—"
            if item is not None and item.price is not None:
                val_s = _usd(item.price) + (f" <span class='cell-p90'>({_esc(item.price_basis)})</span>" if item.price_basis else "")
            elif gap is not None and gap.priced and gap.usd_mid is not None:
                val_s = f"+{_usd(gap.usd_mid)} <span class='cell-p90'>gap mid</span>"
            elif gap is not None and gap.overlaps_term:
                val_s = "<span class='cell-p90'>In commercial terms</span>"
            elif gap is not None:
                val_s = "<span class='cell-p90'>Unpriced gap</span>"
            else:
                val_s = "<span class='muted'>—</span>"

            short_lbl = item.label[:42] + ("…" if item and len(item.label) > 42 else "") if item else "Not addressed"
            extra_style = ' style="background:var(--tint);"' if cell.status == "not_mentioned" else ""

            cells_html.append(
                f"""<td class="matrix-cell {cell_cls}"{extra_style} data-detail-key="{_esc(cell_key)}" data-row-type="{_esc(dom_row_id)}" onclick="openDetail(this)" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();openDetail(this);}}">
  <div class="cell-top">
    <span class="status-pill {pill_cls}">{_esc(st_label)}</span>
    <span class="cell-conf mono">{conf_s}</span>
  </div>
  <div class="cell-summary">{_esc(short_lbl)}</div>
  <div class="cell-val num">{val_s}</div>
</td>"""
            )

        scope_rows_html.append(
            f"""<tr data-clause-row="{_esc(dom_row_id)}">
  <th class="row-label">{_esc(cat_label)}<div class="th-sub mono">{_esc(cat)}</div></th>
  {''.join(cells_html)}
</tr>
<tr class="detail-row" id="detail-row-{_esc(dom_row_id)}" style="display:none;">
  <td colspan="{colspan}" id="detail-slot-{_esc(dom_row_id)}"></td>
</tr>"""
        )

    common_excl_html = (
        f"<p class='detail-note' style='margin-top:12px;'><strong>Common exclusions (excluded / by others across bids, not a gap):</strong> "
        f"{_esc(', '.join(common_exclusions))}.</p>"
        if common_exclusions
        else ""
    )

    # Scope gaps table
    if scope.gaps:
        gap_rows: list[str] = []
        rank_pos = {bid_id: i for i, bid_id in enumerate(ordered_ids)}
        ordered_gaps = sorted(
            scope.gaps,
            key=lambda g: (
                0 if g.priced else (1 if g.overlaps_term is None else 2),
                rank_pos.get(g.bid_id, 999),
                g.category,
            ),
        )
        for g in ordered_gaps:
            vendor = (bids_by_id[g.bid_id].vendor or g.bid_id) if g.bid_id in bids_by_id else g.bid_id
            st_label, pill_cls, _ = _SCOPE_STATUS_DISPLAY.get(g.status, (g.status, "muted", ""))
            if g.priced and g.usd_mid is not None:
                if g.usd_low == g.usd_high:
                    range_html = f"<span class='mono'><strong>{_usd(g.usd_mid)}</strong></span>"
                else:
                    range_html = f"<span class='mono'>{_usd(g.usd_low)} &ndash; <strong>{_usd(g.usd_mid)}</strong> &ndash; {_usd(g.usd_high)}</span>"
            elif g.overlaps_term:
                range_html = '<span class="tag tag-neutral">$0 (in terms)</span>'
            else:
                range_html = '<span class="tag tag-silent">Unpriced</span>'

            if g.peer_sources:
                cite_parts = [f"{ps.doc_id} p.{ps.page}" for ps in g.peer_sources]
                peer_cite = ", ".join(cite_parts)
            else:
                peer_cite = "—"

            gap_rows.append(
                f"""<tr>
  <td><strong>{_esc(vendor)}</strong><div class="muted mono" style="font-size:11px;">{_esc(g.bid_id)}</div></td>
  <td>{_esc(scope_category_label(g.category))}<div class="muted mono" style="font-size:11px;">{_esc(g.category)}</div></td>
  <td><span class="status-pill {pill_cls}">{_esc(st_label)}</span></td>
  <td class="num">{range_html}</td>
  <td>{_esc(g.basis)}</td>
  <td class="mono muted">{_esc(peer_cite)}</td>
</tr>"""
            )
        gaps_table_html = f"""
<h2 style="margin-top:24px;font-size:18px;">
  Scope gaps
  <span class="h2-sub">Priced from peer itemized quotes where available; overlaps with commercial terms are $0 to prevent double counting</span>
</h2>
<table>
  <thead>
    <tr>
      <th>Bid</th>
      <th>Category</th>
      <th>Status</th>
      <th class="num">Priced range (low / mid / high)</th>
      <th>Basis</th>
      <th>Peer citation</th>
    </tr>
  </thead>
  <tbody>
    {''.join(gap_rows)}
  </tbody>
</table>"""
    else:
        gaps_table_html = '<div class="muted-box" style="margin-top:16px;">No scope gaps identified across bids.</div>'

    # Scope clarification drafts
    if scope.clarifications:
        sc_cards: list[str] = []
        for idx, cl in enumerate(scope.clarifications, start=1):
            vendor = (bids_by_id[cl.bid_id].vendor or cl.bid_id) if cl.bid_id in bids_by_id else cl.bid_id
            cat_label = scope_category_label(cl.clause_type)
            src_html = ""
            if cl.source is not None:
                loc = f"{cl.source.doc_id}, p. {cl.source.page}" + (f", line {cl.source.line}" if cl.source.line else "")
                src_html = (
                    f"<div class='clar-source'><span class='mono'>{_esc(loc)}</span>: "
                    f"&ldquo;{_esc(cl.source.quote)}&rdquo;</div>"
                )
            sc_cards.append(
                f"""<div class="clar-card">
  <div class="clar-head">
    <div><strong>{_esc(vendor)}</strong> <span class="muted mono">({_esc(cl.bid_id)})</span> &mdash; <span class="tag tag-neutral">{_esc(cat_label)}</span></div>
    <button type="button" class="copy-btn" onclick="copyClar('scope-clar-body-{idx}', this)">Copy draft</button>
  </div>
  <div class="clar-why"><strong>Why:</strong> {_esc(cl.why)}</div>
  {src_html}
  <div class="clar-body" id="scope-clar-body-{idx}">{_esc(cl.question)}</div>
</div>"""
            )
        scope_clars_html = f"""
<h2 style="margin-top:24px;font-size:18px;">
  Scope clarification drafts
  <span class="h2-sub">For unpriced excluded or unmentioned scope items that at least one peer includes. Fine Print never sends them.</span>
</h2>
<div class="clar-grid">{''.join(sc_cards)}</div>"""
    else:
        scope_clars_html = ""

    n_priced = sum(1 for g in scope.gaps if g.priced)
    n_unpriced = sum(1 for g in scope.gaps if not g.priced and g.overlaps_term is None)

    return f"""
  <section>
    <h2>
      Scope leveling
      <span class="h2-sub">{len(scope.categories)} categories &middot; {len(scope.gaps)} gaps ({n_priced} priced from peer evidence, {n_unpriced} unpriced). Click any cell for verbatim quote and page.</span>
    </h2>
    <table class="matrix-table">
      <thead>
        <tr>
          <th>Scope category</th>
          {matrix_head_cols}
        </tr>
      </thead>
      <tbody>
        {''.join(scope_rows_html)}
      </tbody>
    </table>
    {common_excl_html}
    {gaps_table_html}
    {scope_clars_html}
  </section>"""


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
        verdict_headline = f"Hold the award (risk-adjusted #1: {top_v})"
    else:
        verdict_headline = "Hold the award: not enough bid data"

    paper_id = lvl.paper_lowest_bid
    paper_label = (
        f"{bids_by_id[paper_id].vendor or paper_id}, {_usd(exps_by_id[paper_id].base_price)}"
        if paper_id and paper_id in bids_by_id and paper_id in exps_by_id
        else "N/A"
    )
    best_row = lvl.ranking[0] if lvl.ranking else None
    adj_label = (
        f"{bids_by_id[best_row.bid_id].vendor or best_row.bid_id}, P50 {_usd(best_row.adjusted_p50)}"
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
            tags.append('<span class="tag tag-award">Recommended</span>')
        if row.bid_id == lvl.paper_lowest_bid:
            tags.append('<span class="tag tag-silent">Lowest on paper</span>')
        if exp.unpriced_risks:
            tags.append(f'<span class="tag tag-silent">{len(exp.unpriced_risks)} unpriced</span>')

        if row.base_price is not None:
            bx = _x_pct(row.base_price)
            p10x = _x_pct(row.adjusted_p10)
            p50x = _x_pct(row.adjusted_p50)
            p90x = _x_pct(row.adjusted_p90)
            bar_w = max(0.6, p90x - p10x)
            conn_lo = min(bx, p10x)
            conn_w = max(0.0, p10x - bx)
            is_flagged = lvl.flipped and row.bid_id == lvl.paper_lowest_bid and row.rank != 1
            bar_cls = "range-bar-best" if row.rank == 1 else ("range-bar-flagged" if is_flagged else "range-bar")
            bar_visual = f"""
<div class="bar-track">
  {''.join(grid_lines_html)}
  {f'<div class="base-connector" style="left:{conn_lo:.2f}%;width:{conn_w:.2f}%"></div>' if conn_w > 0.2 else ''}
  <div class="{bar_cls}" style="left:{p10x:.2f}%;width:{bar_w:.2f}%" title="P10 {_usd(row.adjusted_p10)} to P90 {_usd(row.adjusted_p90)}"></div>
  <div class="p50-tick" style="left:{p50x:.2f}%" title="Adjusted P50: {_usd(row.adjusted_p50)}"></div>
  <div class="base-marker" style="left:{bx:.2f}%" title="Cover-sheet price: {_usd(row.base_price)}"></div>
</div>"""
        else:
            bar_visual = '<div class="bar-track"><span class="muted" style="font-size:12px;">Base price missing</span></div>'

        row_cls = "rank-row-best" if row.rank == 1 else (
            "rank-row-flagged" if lvl.flipped and row.bid_id == lvl.paper_lowest_bid else ""
        )
        ranking_rows_html.append(
            f"""<tr class="{row_cls}">
  <td class="rank-num">{row.rank}</td>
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
        crit_badge = '<span class="crit-dot" title="Critical commercial term">critical</span>' if is_crit else ""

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
            flag_html = '<span class="review-dot" title="Requires human review">Needs review</span>' if clause.needs_human else ""

            cells_html.append(
                f"""<td class="matrix-cell cell-{clause.status}" data-detail-key="{_esc(cell_key)}" data-row-type="{_esc(ctype)}" onclick="openDetail(this)" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();openDetail(this);}}">
  <div class="cell-top">
    <span class="status-pill status-{clause.status}">{clause.status.capitalize()}</span>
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

    # --- 3b. Scope Leveling Section (when scope is present) ---
    scope_section_html = ""
    if review.scope is not None:
        scope_section_html = _render_scope_section_html(
            review.scope,
            ordered_ids,
            bids_by_id,
            matrix_head_cols,
            detail_payloads,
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
    <button type="button" class="copy-btn" onclick="copyClar('clar-body-{idx}', this)">Copy draft</button>
  </div>
  <div class="clar-why"><strong>Why:</strong> {_esc(cl.why)}</div>
  {src_html}
  <div class="clar-body" id="clar-body-{idx}">{_esc(cl.question)}</div>
</div>"""
            )
        clarifications_html = '<div class="clar-grid">' + "".join(clar_cards) + "</div>"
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
            f"<td><span class='orig-pill orig-assump'>Assumption</span></td></tr>"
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
    --page: #eeeeee;
    --sheet: #f7f7f7;
    --tint: #e8e8e8;
    --rule: #cfcfcf;
    --rule-soft: #dedede;
    --ink: #0d0d0d;
    --ink-2: #454545;
    --muted: #6a6a6a;
    --red: #e10909;
    --red-wash: #fbe4e4;
    --ochre: #8a5a00;
    --ochre-wash: #fbf1dc;
    --green: #1f5e3b;
    --green-wash: #e6f0e9;
    --serif: "Instrument Serif", "Iowan Old Style", Georgia, "Times New Roman", serif;
    --sans: "Schibsted Grotesk", -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
    --mono: "Geist Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    --grad: linear-gradient(0deg, #6a6a6a 0%, #0d0d0d 100%);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--page);
    color: var(--ink);
    font-family: var(--sans);
    font-size: 14px;
    line-height: 1.5;
    font-variant-numeric: tabular-nums;
    -webkit-font-smoothing: antialiased;
  }}
  .page {{ max-width: 1400px; margin: 0 auto; padding: 0 36px 56px; }}
  .mono {{ font-family: var(--mono); font-size: 12px; }}
  .num {{ font-variant-numeric: tabular-nums; text-align: right; white-space: nowrap; }}
  .muted {{ color: var(--muted); }}
  button:focus-visible, .matrix-cell:focus-visible {{ outline: 2px solid var(--red); outline-offset: 2px; }}

  /* Header */
  .topbar {{
    display: flex; justify-content: space-between; align-items: flex-end; gap: 24px;
    border-bottom: 1px solid var(--rule); padding: 22px 0 16px; margin-bottom: 24px;
  }}
  .brand {{ font-size: 13px; color: var(--muted); }}
  .brand b {{ font-family: var(--serif); font-size: 18px; font-weight: 600; color: var(--ink); margin-right: 10px; letter-spacing: -.01em; }}
  .brand b sup {{ color: var(--red); font-size: .6em; margin-left: 1px; }}
  .pkg-title {{ font-family: var(--serif); font-size: 22px; font-weight: 500; margin: 6px 0 0; letter-spacing: -.01em; }}
  .topbar-meta {{ font-size: 12.5px; color: var(--muted); text-align: right; line-height: 1.7; }}
  .topbar-meta strong {{ color: var(--ink-2); font-weight: 500; }}

  /* Verdict */
  .verdict {{
    background: var(--sheet); border: 1px solid var(--rule); border-top: 3px solid var(--ink);
    padding: 22px 26px 20px; margin-bottom: 28px;
  }}
  .verdict-hold {{ border-top-color: var(--ochre); }}
  .verdict-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 28px; flex-wrap: wrap; }}
  .verdict-badge {{
    display: inline-block; font-size: 11.5px; font-weight: 600; letter-spacing: .06em;
    padding: 3px 8px; border: 1.5px solid currentColor; border-radius: 2px; margin-bottom: 10px;
  }}
  .verdict-award .verdict-badge {{ color: var(--green); }}
  .verdict-hold .verdict-badge {{ color: var(--ochre); }}
  .verdict h1 {{ margin: 0; font-family: var(--serif); font-size: 34px; line-height: 1.15; font-weight: 500; letter-spacing: -.018em; }}
  .verdict-compare {{ display: flex; gap: 0; align-items: stretch; border: 1px solid var(--rule); }}
  .cmp-box {{ padding: 12px 18px; min-width: 250px; background: var(--tint); }}
  .cmp-box + .cmp-box {{ border-left: 1px solid var(--rule); background: var(--sheet); }}
  .cmp-label {{ font-size: 12px; color: var(--muted); }}
  .cmp-val {{ font-size: 15px; font-weight: 600; margin-top: 3px; }}
  .cmp-paper .cmp-val {{ color: var(--red); }}
  .flip-pill, .same-pill {{
    display: inline-block; margin-left: 10px; font-family: var(--sans); font-size: 11px; font-weight: 600;
    letter-spacing: .05em; padding: 3px 8px; border-radius: 2px; vertical-align: 7px;
  }}
  .flip-pill {{ color: var(--red); background: var(--red-wash); }}
  .same-pill {{ color: var(--ink-2); background: var(--rule-soft); }}
  .verdict-reasons {{ margin: 16px 0 0; padding: 14px 0 0; list-style: none; border-top: 1px solid var(--rule-soft); color: var(--ink-2); display: grid; grid-template-columns: repeat(3, 1fr); gap: 20px; }}
  .verdict-reasons li {{ position: relative; padding-left: 16px; font-size: 13.5px; }}
  .verdict-reasons li::before {{ content: ""; position: absolute; left: 0; top: 9px; width: 8px; border-top: 2px solid var(--ink); }}

  /* Sections */
  section {{ margin-bottom: 36px; }}
  h2 {{
    font-family: var(--serif); font-size: 21px; font-weight: 500; letter-spacing: -.01em; color: var(--ink);
    margin: 0 0 12px; display: flex; justify-content: space-between; align-items: baseline; gap: 24px;
  }}
  h2 .h2-sub {{ font-family: var(--sans); font-size: 12.5px; font-weight: 400; color: var(--muted); text-align: right; }}
  .sheet {{ background: var(--sheet); border: 1px solid var(--rule); }}

  /* Tables */
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; background: var(--sheet); }}
  th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--rule-soft); vertical-align: middle; text-align: left; }}
  thead th {{ font-size: 12px; font-weight: 500; color: var(--muted); background: var(--tint); border-bottom: 1px solid var(--rule); }}
  section > table, .two-col table {{ border: 1px solid var(--rule); }}

  /* Ranking */
  .legend {{ display: flex; gap: 22px; align-items: center; font-size: 12px; color: var(--ink-2); margin: -4px 0 10px; }}
  .legend-item {{ display: inline-flex; align-items: center; gap: 7px; }}
  .lg-base {{ width: 9px; height: 9px; border: 1.5px solid var(--ink); background: var(--sheet); transform: rotate(45deg); display: inline-block; }}
  .lg-range {{ width: 24px; height: 9px; background: #c9c9c9; display: inline-block; }}
  .lg-p50 {{ width: 2px; height: 14px; background: var(--ink); display: inline-block; }}
  .axis-header {{ position: relative; height: 16px; min-width: 360px; }}
  .axis-tick {{ position: absolute; top: 0; font-size: 11px; color: var(--muted); font-weight: 400; }}
  .tick-left {{ transform: translateX(0); }}
  .tick-mid {{ transform: translateX(-50%); }}
  .tick-right {{ transform: translateX(-100%); }}
  .bar-cell {{ width: 40%; min-width: 360px; padding: 12px 18px; }}
  .bar-track {{ position: relative; height: 26px; width: 100%; }}
  .bar-track::before {{ content: ""; position: absolute; left: 0; right: 0; top: 50%; border-top: 1px solid var(--rule-soft); }}
  .grid-line {{ position: absolute; top: 0; bottom: 0; width: 0; border-left: 1px dashed var(--rule-soft); }}
  .base-connector {{ position: absolute; top: 50%; height: 0; border-top: 1px dashed #b5b5b5; }}
  .range-bar, .range-bar-best, .range-bar-flagged {{ position: absolute; top: 8px; height: 10px; background: #c9c9c9; border-radius: 1px; }}
  .range-bar-best {{ background: var(--ink); }}
  .range-bar-flagged {{ background: var(--red-wash); border: 1px solid var(--red); top: 7px; height: 12px; }}
  .p50-tick {{ position: absolute; top: 2px; height: 22px; width: 2px; background: var(--ink); transform: translateX(-1px); box-shadow: 0 0 0 1.5px var(--sheet); }}
  .rank-row-flagged .p50-tick {{ background: var(--red); }}
  .base-marker {{ position: absolute; top: 8px; width: 10px; height: 10px; background: var(--sheet); border: 1.5px solid var(--ink); transform: translateX(-5px) rotate(45deg); z-index: 2; }}
  .rank-row-best td {{ background: var(--tint); }}
  .rank-num {{ font-family: var(--serif); font-size: 20px; font-weight: 500; color: var(--muted); width: 48px; text-align: left; }}
  .rank-row-best .rank-num {{ color: var(--ink); font-weight: 600; }}
  .vendor-name {{ font-weight: 600; font-size: 14px; color: var(--ink); }}
  .bid-sub {{ font-size: 11px; color: var(--muted); margin-top: 3px; }}
  .p50-col {{ font-weight: 600; font-size: 14.5px; color: var(--ink); }}
  .rank-row-flagged .p50-col {{ color: var(--red); }}
  .delta {{ color: var(--ink-2); }}

  /* Tags */
  .tag {{ display: inline-block; font-family: var(--sans); font-size: 11px; font-weight: 500; padding: 1px 6px; border-radius: 2px; vertical-align: 1px; margin-left: 4px; white-space: nowrap; }}
  .tag-award {{ background: var(--ink); color: var(--sheet); }}
  .tag-neutral {{ background: var(--rule-soft); color: var(--ink-2); }}
  .tag-critical {{ border: 1px solid var(--ink); color: var(--ink); padding: 0 5px; }}
  .tag-warn {{ background: var(--ochre-wash); color: var(--ochre); }}
  .tag-silent {{ background: var(--red-wash); color: var(--red); }}

  /* Matrix */
  .matrix-table {{ table-layout: fixed; border: 1px solid var(--rule); }}
  .matrix-table thead th:first-child {{ width: 210px; }}
  .matrix-table th.row-label {{ font-weight: 500; font-size: 13.5px; background: var(--sheet); color: var(--ink); border-right: 1px solid var(--rule); }}
  .th-vendor {{ font-size: 13px; font-weight: 600; color: var(--ink); }}
  .th-sub {{ font-size: 11px; color: var(--muted); font-weight: 400; }}
  .crit-dot {{ display: inline-block; font-size: 10.5px; font-weight: 500; color: var(--muted); border: 1px solid var(--rule); padding: 0 4px; border-radius: 2px; margin-left: 6px; vertical-align: 1px; }}
  .review-dot {{ display: inline-block; font-size: 10.5px; font-weight: 600; color: var(--ochre); margin-left: auto; }}
  .matrix-cell {{ cursor: pointer; border-right: 1px solid var(--rule-soft); vertical-align: top; position: relative; }}
  .matrix-cell:hover {{ background: #f3f2ed; }}
  .cell-silent {{ background: #fdf5f6; }}
  .cell-ambiguous {{ background: #fdf8ec; }}
  .cell-silent::before, .cell-ambiguous::before {{ content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: var(--red); }}
  .cell-ambiguous::before {{ background: #c98a00; }}
  .matrix-cell.active-cell {{ outline: 2px solid var(--ink); outline-offset: -2px; background: var(--sheet); }}
  .cell-top {{ display: flex; align-items: center; gap: 8px; margin-bottom: 3px; }}
  .status-pill {{ display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; font-weight: 500; }}
  .status-pill::before {{ content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; }}
  .status-present {{ color: var(--green); }}
  .status-ambiguous {{ color: var(--ochre); }}
  .status-silent {{ color: var(--red); }}
  .cell-conf {{ font-size: 11px; color: var(--muted); }}
  .cell-summary {{ font-size: 13px; color: var(--ink); font-weight: 500; }}
  .cell-val {{ font-size: 12.5px; color: var(--ink-2); text-align: left; margin-top: 1px; }}
  .cell-p90 {{ font-size: 11.5px; color: var(--muted); }}

  /* Evidence panel */
  .detail-row td {{ background: var(--page); padding: 14px; border-bottom: 1px solid var(--rule); }}
  .detail-card {{ background: var(--sheet); border: 1px solid var(--rule); border-top: 3px solid var(--ink); padding: 18px 22px 20px; }}
  .detail-header {{ display: flex; justify-content: space-between; align-items: center; gap: 16px; padding-bottom: 12px; border-bottom: 1px solid var(--rule-soft); margin-bottom: 14px; font-size: 14px; }}
  .detail-header .status-pill {{ margin-left: 8px; }}
  .detail-header .mono {{ margin-left: 8px; }}
  .detail-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 28px; }}
  .detail-subhead {{ font-family: var(--serif); font-size: 15px; font-weight: 600; color: var(--ink); margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
  .detail-subhead .num {{ font-family: var(--sans); font-weight: 400; font-size: 12.5px; }}
  .detail-note {{ font-size: 13px; color: var(--ink-2); margin: 0 0 12px; }}
  .quote-box {{ border-left: 2px solid var(--red); padding: 2px 0 2px 14px; margin-bottom: 14px; }}
  .quote-meta {{ display: flex; justify-content: space-between; gap: 12px; font-size: 11.5px; color: var(--muted); margin-bottom: 4px; }}
  .quote-box blockquote {{ margin: 0; font-family: var(--serif); font-size: 15px; line-height: 1.6; color: var(--ink); white-space: normal; }}
  .formula-box {{ background: var(--ink); color: #ecebe4; border-radius: 3px; padding: 10px 12px; margin-bottom: 12px; word-break: break-word; line-height: 1.6; }}
  .mini-table {{ border: 1px solid var(--rule-soft); }}
  .mini-table th, .mini-table td {{ padding: 6px 9px; font-size: 12px; }}
  .mini-table td:last-child {{ white-space: nowrap; }}
  .orig-pill {{ display: inline-block; font-size: 10.5px; font-weight: 600; letter-spacing: .03em; padding: 1px 6px; border-radius: 2px; }}
  .orig-doc {{ background: var(--green-wash); color: var(--green); }}
  .orig-assump {{ background: var(--ochre-wash); color: var(--ochre); }}
  .orig-forecast {{ background: var(--rule-soft); color: var(--ink-2); }}
  .dropped-box {{ margin-top: 12px; padding: 9px 12px; background: var(--red-wash); color: var(--red); font-size: 12px; }}
  .dropped-box ul {{ margin: 4px 0 0; padding-left: 18px; }}
  .muted-box {{ padding: 10px 12px; background: var(--tint); border: 1px dashed var(--rule); color: var(--muted); font-size: 13px; }}
  .close-btn, .copy-btn {{ background: var(--sheet); border: 1px solid var(--ink); color: var(--ink); font: inherit; font-size: 12px; font-weight: 500; padding: 4px 11px; border-radius: 2px; cursor: pointer; }}
  .close-btn:hover, .copy-btn:hover {{ background: var(--ink); color: var(--sheet); }}

  /* Clarifications */
  .clar-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(420px, 1fr)); gap: 14px; }}
  .clar-card {{ border: 1px solid var(--rule); padding: 16px 18px; background: var(--sheet); }}
  .clar-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 8px; }}
  .clar-why {{ font-size: 13px; color: var(--ink-2); margin-bottom: 8px; }}
  .clar-source {{ font-size: 12px; color: var(--muted); border-left: 2px solid var(--red); padding: 2px 0 2px 10px; margin-bottom: 10px; }}
  .clar-body {{ font-family: var(--serif); font-size: 14px; line-height: 1.6; color: var(--ink); background: var(--tint); border: 1px solid var(--rule-soft); padding: 12px 14px; }}

  .two-col {{ display: grid; grid-template-columns: 1fr 1.3fr; gap: 24px; }}
  .drivers-list {{ margin: 12px 0 0; padding-left: 18px; font-size: 12.5px; color: var(--ink-2); }}
  .drivers-list li {{ margin: 3px 0; }}

  .run-footer {{ border-top: 1px solid var(--rule); padding-top: 16px; margin-top: 28px; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--muted); }}

  @media (max-width: 980px) {{
    .detail-grid, .two-col, .verdict-reasons {{ grid-template-columns: 1fr; }}
    .page {{ padding: 0 16px 40px; }}
  }}
  @media print {{
    body {{ background: #fff; }}
    .page {{ padding: 0; max-width: none; }}
    .close-btn, .copy-btn {{ display: none; }}
    .verdict, .clar-card, .detail-card {{ break-inside: avoid; }}
    .cell-silent, .cell-ambiguous, .rank-row-best td {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
    .range-bar-best, .range-bar-flagged, .formula-box, .tag-award {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  }}
  /* Fine Print identity: grey paper, one signal red, serif headlines with a grey-to-ink text gradient,
     bracketed monospace labels, squircle corners where the browser supports corner-shape. */
  body {{ font-size: 14px; }}
  .topbar {{ border-bottom: 0; padding: 26px 0 18px; position: relative; }}
  .topbar::before {{ content: ""; position: absolute; left: -36px; right: -36px; top: 0; height: 6px; background: var(--red); }}
  .brand {{ font-family: var(--mono); font-size: 12px; }}
  .brand b {{ font-family: var(--sans); font-weight: 500; font-size: 18px; letter-spacing: -.01em; }}
  .brand b::before {{ content: ""; display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: var(--red); margin-right: 8px; vertical-align: 1px; }}
  .brand b sup {{ display: none; }}
  .pkg-title, .verdict h1, h2, .rank-num, .detail-subhead {{ font-family: var(--serif); font-weight: 400; letter-spacing: 0; }}
  .pkg-title {{ font-size: 30px; line-height: 1.25; margin-top: 8px; }}
  .verdict h1 {{ font-size: 44px; line-height: 1.27; }}
  h2 {{ font-size: 32px; line-height: 1.27; margin-bottom: 14px; }}
  .pkg-title, .verdict h1 .vh, h2 .h2t {{ background-image: var(--grad); -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; }}
  .verdict h1 {{ background-image: var(--grad); -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent; }}
  .verdict h1 .flip-pill, .verdict h1 .same-pill {{ -webkit-text-fill-color: currentColor; }}
  h2 {{ color: var(--ink); }}
  h2 .h2-sub {{ font-family: var(--mono); font-size: 11.5px; line-height: 1.6; max-width: 640px; }}
  .topbar-meta {{ font-family: var(--mono); font-size: 11.5px; }}
  .verdict {{ border: 1px solid var(--rule); border-top: 1px solid var(--rule); background: var(--sheet); border-radius: 14px; padding: 26px 30px 24px; }}
  .verdict-badge {{ font-family: var(--mono); font-weight: 500; letter-spacing: 0; border-width: 1px; border-radius: 999px; padding: 5px 12px; }}
  .verdict-badge::before {{ content: "["; }} .verdict-badge::after {{ content: "]"; }}
  .verdict-award .verdict-badge {{ color: var(--red); border-color: #f18e8e; }}
  .verdict-compare {{ border-radius: 10px; overflow: hidden; }}
  .cmp-label {{ font-family: var(--mono); font-size: 11px; }}
  .cmp-val {{ font-family: var(--mono); font-weight: 500; }}
  .cmp-plain {{ display: block; font-family: var(--sans); font-size: 11.5px; color: var(--muted); margin-top: 2px; }}
  .flip-pill, .same-pill {{ font-family: var(--mono); font-weight: 500; letter-spacing: 0; border-radius: 999px; padding: 4px 10px; }}
  .flip-pill {{ background: transparent; border: 1px solid #f18e8e; }}
  .verdict-reasons li::before {{ width: 7px; height: 7px; border: 0; background: var(--red); top: 7px; }}
  .legend {{ font-family: var(--mono); font-size: 11.5px; flex-wrap: wrap; }}
  .lg-base, .base-marker {{ transform: none; }}
  .base-marker {{ transform: translateX(-5px); }}
  .lg-p50 {{ width: 9px; height: 9px; background: var(--red); }}
  .p50-tick {{ background: var(--red); width: 3px; }}
  .range-bar-best {{ background: var(--ink); }}
  .rank-num {{ font-size: 26px; }}
  .tag {{ font-family: var(--mono); border-radius: 999px; padding: 1px 8px; }}
  thead th {{ font-family: var(--mono); font-size: 11px; font-weight: 400; background: var(--tint); }}
  table {{ background: var(--sheet); }}
  section > table, .two-col table, .matrix-table {{ border-radius: 12px; overflow: hidden; border-collapse: separate; border-spacing: 0; }}
  .matrix-cell:hover {{ background: #efefef; }}
  .cell-silent {{ background: #fbeeee; }}
  .cell-ambiguous {{ background: #f8f2e4; }}
  .detail-card {{ border-top: 1px solid var(--rule); border-radius: 14px; }}
  .detail-subhead {{ font-size: 22px; }}
  .detail-subhead .num {{ font-family: var(--mono); }}
  .quote-box blockquote, .clar-body {{ font-family: var(--serif); font-size: 18px; line-height: 1.45; }}
  .quote-meta {{ font-family: var(--mono); }}
  .formula-box {{ background: #141414; border-radius: 10px; }}
  .orig-pill {{ font-family: var(--mono); font-weight: 500; letter-spacing: 0; border-radius: 999px; padding: 1px 8px; }}
  .clar-card {{ border-radius: 14px; }}
  .clar-body {{ font-size: 16px; border-radius: 8px; }}
  .muted-box, .dropped-box {{ border-radius: 8px; }}
  .close-btn, .copy-btn {{ font-family: var(--mono); font-weight: 400; border-radius: 6px; padding: 6px 12px; background: #dcdcdc; border-color: #d0d0d0; }}
  .close-btn:hover, .copy-btn:hover {{ background: #141414; color: #fff; }}
  .run-footer {{ font-family: var(--mono); font-size: 11px; }}
  @supports (corner-shape: superellipse(2)) {{
    .verdict, .detail-card, .clar-card, section > table, .two-col table, .matrix-table {{ corner-shape: superellipse(2); border-radius: 24px; }}
    .verdict-compare, .formula-box, .clar-body, .muted-box, .dropped-box, .close-btn, .copy-btn {{ corner-shape: superellipse(2); border-radius: 12px; }}
  }}
</style>
</head>
<body>
<div class="page">
  <header class="topbar">
    <div>
      <div class="brand"><b>Fine Print<sup>*</sup></b>Commercial terms review</div>
      <div class="pkg-title">{_esc(review.package_id)}, {_esc(ctx.get('project', ''))}</div>
    </div>
    <div class="topbar-meta">
      <div>Equipment class <strong>{_esc(str(ctx.get('equipment_class', '')))}</strong> &nbsp; Currency <strong>{_esc(ctx.get('currency', 'USD'))}</strong></div>
      <div>Quoted <strong>{_esc(ctx.get('quote_date', '—'))}</strong> &nbsp; Expected award <strong>{_esc(ctx.get('expected_award_date', '—'))}</strong> &nbsp; Need on site <strong>{_esc(ctx.get('need_on_site_date', '—'))}</strong></div>
    </div>
  </header>

  <section class="verdict {verdict_cls}">
    <div class="verdict-top">
      <div>
        <div class="verdict-badge">{verdict_badge}</div>
        <h1>{_esc(verdict_headline)} {flip_pill}</h1>
      </div>
      <div class="verdict-compare">
        <div class="cmp-box cmp-paper">
          <div class="cmp-label">[cheapest quote]</div>
          <div class="cmp-val">{_esc(paper_label)}</div>
        </div>
        <div class="cmp-box">
          <div class="cmp-label">[lowest true cost · P50]</div>
          <div class="cmp-val">{_esc(adj_label)}</div>
          <span class="cmp-plain">most likely total once the fine print is priced</span>
        </div>
      </div>
    </div>
    <ul class="verdict-reasons">{reasons_li}</ul>
  </section>

  <section>
    <h2>
      Ranking by true cost
      <span class="h2-sub">[quoted price + the priced fine print] P50 = most likely total cost; P10 to P90 = good case to bad case. Seeded Monte Carlo, N = 4,000.</span>
    </h2>
    <div class="legend">
      <span class="legend-item"><span class="lg-base"></span> quoted (cover-sheet) price</span>
      <span class="legend-item"><span class="lg-range"></span> true cost, P10 to P90 (good to bad case)</span>
      <span class="legend-item"><span class="lg-p50"></span> P50, most likely total cost</span>
    </div>
    <table>
      <thead>
        <tr>
          <th>Rank</th>
          <th>Bid</th>
          <th class="bar-cell" style="padding-top:6px;padding-bottom:6px;">
            <div class="axis-header">{''.join(ticks_html)}</div>
          </th>
          <th class="num">Cover sheet</th>
          <th class="num">Fine print, P50</th>
          <th class="num">P10</th>
          <th class="num">P50</th>
          <th class="num">P90</th>
        </tr>
      </thead>
      <tbody>
        {''.join(ranking_rows_html)}
      </tbody>
    </table>
  </section>

  <section>
    <h2>
      Commercial terms
      <span class="h2-sub">Click any cell for the verbatim quote, page and line, verified parameters and the exposure formula</span>
    </h2>
    <table class="matrix-table">
      <thead>
        <tr>
          <th>Clause</th>
          {matrix_head_cols}
        </tr>
      </thead>
      <tbody>
        {''.join(matrix_rows_html)}
      </tbody>
    </table>
  </section>
{scope_section_html}
  <section>
    <h2>
      Lead-time forecast
      <span class="h2-sub">Sets the escalation window, LD delay risk, warranty erosion and deposit financing</span>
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
          <th>Ship date, P10 &rarr; P50 &rarr; P90</th>
          <th>Method and calibration</th>
        </tr>
      </thead>
      <tbody>
        {''.join(lt_rows_html)}
      </tbody>
    </table>
    <ul class="drivers-list">
      {lt_notes_html}
      <li><strong>Data source</strong>: {_esc(lt_src_str)}</li>
    </ul>
  </section>

  <section>
    <h2>
      Clarification drafts
      <span class="h2-sub">For silent or ambiguous critical terms, uncapped escalation and excluded LDs. Fine Print never sends them.</span>
    </h2>
    {clarifications_html}
  </section>

  <section>
    <h2>
      Project context and assumptions
      <span class="h2-sub">Assumptions are yours to change in context.json; they are kept apart from cited facts</span>
    </h2>
    <div class="two-col">
      <div>
        <table>
          <thead><tr><th>Project parameter</th><th>Value</th></tr></thead>
          <tbody>{''.join(ctx_rows)}</tbody>
        </table>
      </div>
      <div>
        <table>
          <thead><tr><th>Assumption</th><th>Value</th><th>Origin</th></tr></thead>
          <tbody>{''.join(assump_rows)}</tbody>
        </table>
      </div>
    </div>
  </section>

  <footer class="run-footer">
    <div class="mono">
      Model {_esc(run.get('model', '—'))} &nbsp;
      Model cost ${float(run.get('cost_usd', 0.0)):.4f} &nbsp; Model latency {float(run.get('llm_latency_s', 0.0)):.1f}s
      {'(live run, replayed from cache) ' if run.get('bids_cached', 0) else ''}&nbsp;
      Wall time {float(run.get('latency_s', 0.0)):.2f}s &nbsp;
      Cached bids {run.get('bids_cached', 0)}/{run.get('bids_total', len(review.bids))}
    </div>
    <div>
      Generated {_esc(run.get('finished_at', ''))}. All vendors and historical data in the demo packages are synthetic.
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
