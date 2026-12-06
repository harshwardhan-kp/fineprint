#!/usr/bin/env python3
"""Generate synthetic procurement quote PDFs, context.json files, and lead_time_history.csv.

All vendors, project names, model designations, prices, and historical orders are 100% synthetic
and generated deterministically for the Fine Print hackathon prototype.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import math
import random
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"


# ---------------------------------------------------------------------------
# Shared ReportLab helpers
# ---------------------------------------------------------------------------

def _make_styles(accent: colors.Color, font_name: str = "Helvetica") -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    bold = f"{font_name}-Bold" if font_name != "Times-Roman" else "Times-Bold"
    italic = f"{font_name}-Oblique" if font_name == "Helvetica" else (
        "Times-Italic" if font_name == "Times-Roman" else f"{font_name}-Oblique"
    )
    return {
        "title": ParagraphStyle(
            "FPTitle", parent=base["Title"], fontName=bold, fontSize=16,
            leading=20, textColor=accent, spaceAfter=4, alignment=0,
        ),
        "subtitle": ParagraphStyle(
            "FPSubtitle", parent=base["Normal"], fontName=font_name, fontSize=9.5,
            leading=13, textColor=colors.HexColor("#444444"), spaceAfter=8,
        ),
        "h1": ParagraphStyle(
            "FPH1", parent=base["Heading1"], fontName=bold, fontSize=11.5,
            leading=15, textColor=accent, spaceBefore=10, spaceAfter=4,
        ),
        "h2": ParagraphStyle(
            "FPH2", parent=base["Heading2"], fontName=bold, fontSize=10,
            leading=13, textColor=colors.HexColor("#222222"), spaceBefore=7, spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "FPBody", parent=base["Normal"], fontName=font_name, fontSize=9.2,
            leading=13.0, textColor=colors.HexColor("#1a1a1a"), spaceAfter=5,
        ),
        "bullet": ParagraphStyle(
            "FPBullet", parent=base["Normal"], fontName=font_name, fontSize=9.0,
            leading=12.5, leftIndent=14, firstLineIndent=-8, spaceAfter=3.5,
            textColor=colors.HexColor("#1a1a1a"),
        ),
        "footnote": ParagraphStyle(
            "FPFootnote", parent=base["Normal"], fontName=italic, fontSize=7.8,
            leading=10.5, textColor=colors.HexColor("#333333"), spaceAfter=3,
        ),
        "mono": ParagraphStyle(
            "FPMono", parent=base["Normal"], fontName="Courier", fontSize=8.6,
            leading=12.0, textColor=colors.HexColor("#1a1a1a"), spaceAfter=4,
        ),
        "cell": ParagraphStyle(
            "FPCell", parent=base["Normal"], fontName=font_name, fontSize=8.5,
            leading=11.2, textColor=colors.HexColor("#1a1a1a"),
        ),
        "cell_bold": ParagraphStyle(
            "FPCellBold", parent=base["Normal"], fontName=bold, fontSize=8.5,
            leading=11.2, textColor=colors.HexColor("#111111"),
        ),
        "cell_hdr": ParagraphStyle(
            "FPCellHdr", parent=base["Normal"], fontName=bold, fontSize=8.5,
            leading=11.2, textColor=colors.white,
        ),
    }


def _header_footer(vendor_name: str, quote_ref: str, accent: colors.Color):
    def _draw(canvas, doc):
        canvas.saveState()
        w, h = letter
        canvas.setStrokeColor(accent)
        canvas.setLineWidth(0.6)
        canvas.line(0.65 * inch, h - 0.55 * inch, w - 0.65 * inch, h - 0.55 * inch)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.setFillColor(accent)
        canvas.drawString(0.65 * inch, h - 0.48 * inch, vendor_name)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawRightString(w - 0.65 * inch, h - 0.48 * inch, f"Quotation Ref: {quote_ref}")

        canvas.setStrokeColor(colors.HexColor("#cccccc"))
        canvas.line(0.65 * inch, 0.58 * inch, w - 0.65 * inch, 0.58 * inch)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(
            0.65 * inch, 0.43 * inch,
            "CONFIDENTIAL COMMERCIAL PROPOSAL - SYNTHETIC TEST DOCUMENT"
        )
        canvas.drawRightString(w - 0.65 * inch, 0.43 * inch, f"Page {doc.page}")
        canvas.restoreState()
    return _draw


def _build_pdf(path: Path, story: list[Any], vendor_name: str, quote_ref: str, accent: colors.Color) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(path),
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.78 * inch,
        bottomMargin=0.75 * inch,
        title=f"{vendor_name} - {quote_ref}",
        author="Fine Print Synthetic Generator",
    )
    fn = _header_footer(vendor_name, quote_ref, accent)
    doc.build(story, onFirstPage=fn, onLaterPages=fn)


def _styled_table(
    rows: list[list[Any]],
    col_widths: list[float],
    accent: colors.Color,
    styles: dict[str, ParagraphStyle],
    header: bool = True,
) -> Table:
    wrapped: list[list[Any]] = []
    for r_idx, row in enumerate(rows):
        out_row = []
        for c_idx, val in enumerate(row):
            if isinstance(val, Paragraph):
                out_row.append(val)
            elif header and r_idx == 0:
                out_row.append(Paragraph(str(val), styles["cell_hdr"]))
            else:
                out_row.append(Paragraph(str(val), styles["cell"]))
        wrapped.append(out_row)

    tbl = Table(wrapped, colWidths=col_widths, repeatRows=1 if header else 0)
    cmds = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    if header:
        cmds.append(("BACKGROUND", (0, 0), (-1, 0), accent))
        cmds.append(("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f8fa")]))
    else:
        cmds.append(("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, colors.HexColor("#f7f8fa")]))
    tbl.setStyle(TableStyle(cmds))
    return tbl


# ---------------------------------------------------------------------------
# Package 1: data/switchgear_480v (Dev package, 4 quotes)
# ---------------------------------------------------------------------------

def build_switchgear_context() -> dict[str, Any]:
    return {
        "package_id": "SWGR-480V",
        "project": "Project Alpha (synthetic data center)",
        "equipment_class": "switchgear",
        "currency": "USD",
        "quote_date": "2026-11-20",
        "expected_award_date": "2026-12-20",
        "award_date_latest": "2027-01-31",
        "need_on_site_date": "2027-11-15",
        "energization_date": "2028-02-01",
        "delay_cost_per_week": 85000,
        "assumptions": {
            "commodity_share": {"copper": 0.22, "steel": 0.12},
            "commodity_annual_vol": {"copper": 0.24, "steel": 0.18},
            "commodity_annual_drift": {"copper": 0.04, "steel": 0.02},
            "requote_uplift_pct": [0.02, 0.06],
            "freight_pct_if_excluded": [0.015, 0.035],
            "cost_of_capital_annual": 0.09,
            "warranty_value_pct_per_year": 0.015,
            "cancel_probability": 0.03,
            "tariff_change_probability": 0.25,
            "tariff_change_pct": [0.05, 0.15],
            "imported_share": 0.4,
            "site_not_ready_probability": 0.3,
            "site_not_ready_months": [1, 4],
            "change_order_hours_expected": [120, 400],
        },
    }


def generate_vendor_a_meridian(out_dir: Path) -> None:
    """Mid-tier bid ($1,785,000) with AMBIGUOUS escalation (body cap 5% vs Footnote 3 uncapped)."""
    accent = colors.HexColor("#1f4e79")
    s = _make_styles(accent)
    story: list[Any] = []

    # Page 1: Cover Letter & Pricing Summary
    story.append(Paragraph("MERIDIAN POWER ASSEMBLIES LLC", s["title"]))
    story.append(Paragraph(
        "4400 Industrial Parkway, Columbus, OH 43228 | Commercial Proposals Division | Ref: MPA-2026-480V-112",
        s["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.0, color=accent, spaceAfter=8))

    story.append(Paragraph("Date: November 20, 2026", s["body"]))
    story.append(Paragraph(
        "To: Procurement Manager, Project Alpha (synthetic data center)<br/>"
        "Subject: Commercial Proposal for 480 V Low-Voltage Switchgear Package (SWGR-480V)",
        s["body"],
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        "Dear Sir or Madam,<br/><br/>"
        "Meridian Power Assemblies LLC (\"Seller\") is pleased to submit this formal quotation for the design, "
        "manufacture, factory acceptance testing, and delivery of our QX-480 Series low-voltage metal-enclosed "
        "drawout switchgear lineups for Project Alpha (synthetic data center). This proposal is submitted in "
        "accordance with Buyer's RFQ Package SWGR-480V and is subject to the commercial terms, general "
        "conditions, and footnotes set forth herein.",
        s["body"],
    ))

    story.append(Paragraph("1. Pricing Summary & Bill of Materials", s["h1"]))
    bom_rows = [
        ["Item", "Description", "Qty", "Extended Price (USD)"],
        ["01", "QX-480 Series 4000A 480V Main-Tie-Main Switchgear Lineup (65kAIC, Copper Bus)", "2", "$1,240,000"],
        ["02", "QX-480 Series 2500A Distribution Switchgear Sections with Arc-Flash Mitigation", "2", "$415,000"],
        ["03", "Factory Witness Testing, Submittal Drawings, and O&M Documentation", "1 Lot", "$55,000"],
        ["04", "On-Site Startup, Functional Testing, and Commissioning Support (Included)", "1 Lot", "$75,000"],
        [Paragraph("<b>TOTAL</b>", s["cell_bold"]),
         Paragraph("<b>Total Lump-Sum Base Price (USD)</b>", s["cell_bold"]),
         "",
         Paragraph("<b>$1,785,000</b>", s["cell_bold"])],
    ]
    story.append(_styled_table(bom_rows, [0.55 * inch, 4.45 * inch, 0.7 * inch, 1.5 * inch], accent, s))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Total Contract Base Price: USD $1,785,000 (One Million Seven Hundred Eighty-Five Thousand US Dollars), "
        "subject to the commercial adjustments and footnotes stated in Sections 3 and 4.",
        s["body"],
    ))

    story.append(Paragraph("2. Technical Scope Summary", s["h1"]))
    story.append(Paragraph(
        "All QX-480 Series switchgear assemblies are UL 1558 listed, rated 480V AC, 3-phase, 4-wire, 60 Hz, "
        "with silver-plated electrolytic copper main busbars, NEMA 1 indoor enclosures, insulated-case drawout "
        "circuit breakers with microprocessor trip units, and Modbus TCP metering interfaces. Field startup "
        "and commissioning services by a certified Meridian field engineer are included in the base price above.",
        s["body"],
    ))

    # Page 2: Commercial Terms
    story.append(PageBreak())
    story.append(Paragraph("3. Commercial Terms & Conditions", s["h1"]))

    story.append(Paragraph("3.1 Price Validity", s["h2"]))
    story.append(Paragraph(
        "This quotation shall remain valid and open for acceptance for sixty (60) calendar days from the "
        "quotation date of November 20, 2026 (expiring January 19, 2027). Thereafter, pricing and manufacturing "
        "slot allocation are subject to written reconfirmation by Seller.",
        s["body"],
    ))

    story.append(Paragraph("3.2 Delivery Schedule & Lead Time", s["h2"]))
    story.append(Paragraph(
        "Estimated manufacturing lead time is thirty-six (36) to forty (40) weeks ARO (after receipt of an "
        "unconditional Purchase Order and initial milestone payment). Submittal drawings will be issued within "
        "four (4) weeks ARO.",
        s["body"],
    ))

    story.append(Paragraph("3.3 Delivery Terms & Freight", s["h2"]))
    story.append(Paragraph(
        "Equipment shall be delivered FOB Destination (Project Alpha jobsite), with standard flatbed freight "
        "and transit insurance included in the quoted base price. Offloading and rigging at site remain Buyer's "
        "responsibility.",
        s["body"],
    ))

    story.append(Paragraph("3.4 Payment Terms", s["h2"]))
    story.append(Paragraph(
        "Payment shall be made in US Dollars in accordance with the following milestone schedule: fifteen percent "
        "(15%) non-refundable deposit upon Purchase Order issuance; twenty-five percent (25%) upon submittal "
        "drawing approval; fifty percent (50%) upon shipment from factory; and ten percent (10%) retention "
        "payable net thirty (30) days following delivery.",
        s["body"],
    ))

    story.append(Paragraph("3.5 Price Escalation (Subject to Footnote 3)", s["h2"]))
    story.append(Paragraph(
        "Quoted pricing is based on COMEX Copper and CRU Steel benchmark indices as of the quotation date. "
        "Commodity escalation applies to thirty percent (30%) of the base contract price through shipment, "
        "subject to a deadband trigger of three percent (3%) and a maximum price escalation cap of five percent "
        "(5%) of the base contract price. See Footnote 3 on Page 3 for raw material surcharge mechanics.*",
        s["body"],
    ))

    story.append(Paragraph("3.6 Liquidated Damages", s["h2"]))
    story.append(Paragraph(
        "For unexcused delivery delays solely attributable to Seller exceeding a fourteen (14) day grace period "
        "beyond the committed ship date, Seller agrees to liquidated damages at the rate of zero point five "
        "percent (0.5%) of the delayed equipment value per full week of delay, up to an aggregate maximum cap "
        "of seven point five percent (7.5%) of the total Purchase Order value.",
        s["body"],
    ))

    # Page 3: General Conditions, Exclusions & Footnotes
    story.append(PageBreak())
    story.append(Paragraph("4. General Conditions, Clarifications & Exclusions", s["h1"]))

    story.append(Paragraph("4.1 Warranty", s["h2"]))
    story.append(Paragraph(
        "Seller warrants all QX-480 Series equipment against defects in materials and workmanship for a period "
        "of twelve (12) months from energization or eighteen (18) months from shipment, whichever occurs first.",
        s["body"],
    ))

    story.append(Paragraph("4.2 Tariffs and Import Duties", s["h2"]))
    story.append(Paragraph(
        "Quoted pricing reflects customs duties and tariffs in effect on the quotation date. Buyer shall "
        "reimburse Seller at actual documented cost for any newly enacted or increased import tariffs, "
        "countervailing duties, or border taxes imposed on imported sub-components after the quotation date.",
        s["body"],
    ))

    story.append(Paragraph("4.3 Storage and Site Readiness", s["h2"]))
    story.append(Paragraph(
        "If Buyer is unable to accept delivery on the scheduled ship date, Seller will provide up to thirty (30) "
        "calendar days of climate-controlled warehouse storage at no charge. Storage beyond thirty (30) days "
        "shall be invoiced at $4,500 per month (prorated weekly), plus double-handling charges if applicable.",
        s["body"],
    ))

    story.append(Paragraph("4.4 Cancellation", s["h2"]))
    story.append(Paragraph(
        "In the event Buyer cancels this order for convenience after engineering release, Buyer shall pay a "
        "cancellation fee equal to twenty percent (20%) of the total contract value, or actual documented "
        "costs plus reasonable profit, whichever is greater.",
        s["body"],
    ))

    story.append(Paragraph("4.5 Change Orders & Field Rates", s["h2"]))
    story.append(Paragraph(
        "Buyer-directed engineering or scope changes after submittal freeze shall be billed on a time-and-materials "
        "basis at a standard engineering/shop labor rate of $185 per hour plus a fifteen percent (15%) markup "
        "on purchased materials and subcontracted services.",
        s["body"],
    ))

    story.append(Paragraph("4.6 Standard Exclusions", s["h2"]))
    for ex in [
        "Concrete housekeeping pads, anchor bolts, and inter-section power cabling are excluded.",
        "Third-party NETA acceptance testing and utility interconnect fees are excluded.",
        "Overtime or weekend factory witness testing is excluded unless authorized via written change order.",
    ]:
        story.append(Paragraph(f"• {ex}", s["bullet"]))

    story.append(Spacer(1, 14))
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#999999"), spaceAfter=6))
    story.append(Paragraph("FOOTNOTES & SPECIAL COMMERCIAL NOTICES", s["h2"]))
    story.append(Paragraph(
        "Footnote 1: All submittals are provided in electronic PDF and AutoCAD format; hardcopy binders upon request.",
        s["footnote"],
    ))
    story.append(Paragraph(
        "Footnote 2: Seismic qualification is certified to IBC Seismic Design Category C.",
        s["footnote"],
    ))
    story.append(Paragraph(
        "*Footnote 3 (Raw Material Surcharge Override): Notwithstanding the 5% cap referenced in Section 3.5, "
        "in the event COMEX Copper or CRU Steel mill indices rise by more than three percent (3%) between "
        "quotation date and factory shipment, Seller reserves the right to pass through actual documented "
        "copper and electrical steel surcharges to Buyer in full without an upper ceiling.",
        s["footnote"],
    ))

    _build_pdf(out_dir / "vendor_a_meridian_switchgear.pdf", story, "Meridian Power Assemblies LLC", "MPA-2026-480V-112", accent)


def generate_vendor_b_kestrel(out_dir: Path) -> None:
    """Clean winner ($1,680,000) with strong buyer-friendly terms and fast lead time."""
    accent = colors.HexColor("#1b5e20")
    s = _make_styles(accent)
    story: list[Any] = []

    # Page 1: Cover & BOM
    story.append(Paragraph("KESTREL ELECTRICS CORP.", s["title"]))
    story.append(Paragraph(
        "880 Commerce Boulevard, Charlotte, NC 28273 | Mission Critical Power Division | Proposal #KE-26-8841",
        s["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.0, color=accent, spaceAfter=8))

    story.append(Paragraph("Proposal Date: November 20, 2026", s["body"]))
    story.append(Paragraph(
        "Prepared For: Project Alpha (synthetic data center) — Procurement Team<br/>"
        "Equipment Package: SWGR-480V (480 V Main & Distribution Switchgear)",
        s["body"],
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        "Kestrel Electrics Corp. is pleased to offer our KE-4800 ProLine 480V drawout switchgear package "
        "engineered specifically for hyperscale and enterprise data center reliability. Our vertically integrated "
        "North Carolina assembly facility enables shorter lead times and firm commercial commitments.",
        s["body"],
    ))

    story.append(Paragraph("1. Commercial Price Schedule", s["h1"]))
    bom_rows = [
        ["Line", "Scope Description", "Qty", "Amount (USD)"],
        ["1", "KE-4800 ProLine 4000A 480V M-T-M Drawout Switchgear Lineup (65kAIC)", "2", "$1,165,000"],
        ["2", "KE-4800 ProLine 2500A Distribution Switchgear Sections, Copper Bus", "2", "$395,000"],
        ["3", "Submittals, Short-Circuit Coordination Study & Factory Witness Test", "1 Lot", "$52,000"],
        ["4", "Field Startup, Commissioning & Operator Training (Included)", "1 Lot", "$68,000"],
        [Paragraph("<b>TOTAL</b>", s["cell_bold"]),
         Paragraph("<b>Firm Total Package Price (USD)</b>", s["cell_bold"]),
         "",
         Paragraph("<b>$1,680,000</b>", s["cell_bold"])],
    ]
    story.append(_styled_table(bom_rows, [0.55 * inch, 4.45 * inch, 0.7 * inch, 1.5 * inch], accent, s))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Lump-Sum Base Price: $1,680,000 USD (One Million Six Hundred Eighty Thousand US Dollars), inclusive of "
        "freight, factory witness testing, and on-site startup and commissioning.",
        s["body"],
    ))

    story.append(Paragraph("2. Technical Overview", s["h1"]))
    story.append(Paragraph(
        "The KE-4800 ProLine assembly is UL 1558 / ANSI C37.20.1 certified, featuring tin-plated copper busbars, "
        "front-accessible drawout air circuit breakers, optical arc-flash relays, and native BACnet/Modbus "
        "telemetry. Full factory-authorized startup and commissioning (up to ten (10) engineer-days on site) "
        "is included in the base contract price.",
        s["body"],
    ))

    # Page 2: Commercial Terms
    story.append(PageBreak())
    story.append(Paragraph("3. Commercial Terms", s["h1"]))

    story.append(Paragraph("3.1 Proposal Validity", s["h2"]))
    story.append(Paragraph(
        "Pricing and terms in this proposal are valid for ninety (90) calendar days from the proposal date "
        "of November 20, 2026 (through February 18, 2027).",
        s["body"],
    ))

    story.append(Paragraph("3.2 Manufacturing Lead Time", s["h2"]))
    story.append(Paragraph(
        "Committed manufacturing lead time is thirty (30) to thirty-four (34) weeks ARO (after receipt of "
        "Purchase Order). Kestrel reserves dedicated busbar and breaker inventory upon PO execution.",
        s["body"],
    ))

    story.append(Paragraph("3.3 Commodity Escalation Cap", s["h2"]))
    story.append(Paragraph(
        "Kestrel absorbs normal commodity fluctuations through our forward hedging program. Any commodity "
        "escalation is strictly limited to copper and steel representing fifteen percent (15%) of base price, "
        "applies only if the COMEX Copper & Steel composite index rises by more than five percent (5%) above "
        "the quotation-date baseline prior to delivery, and is hard-capped at a maximum of two percent (2%) "
        "of total contract value.",
        s["body"],
    ))

    story.append(Paragraph("3.4 Tariffs and Customs Duties", s["h2"]))
    story.append(Paragraph(
        "All applicable customs duties, import tariffs, and federal excise taxes are included in the quoted "
        "price. No tariff pass-through or duty surcharge applies to this contract.",
        s["body"],
    ))

    story.append(Paragraph("3.5 Delivery Terms", s["h2"]))
    story.append(Paragraph(
        "Equipment is quoted DDP (Delivered Duty Paid) Project Alpha Jobsite, with dedicated air-ride freight "
        "and full replacement transit insurance included.",
        s["body"],
    ))

    story.append(Paragraph("3.6 Payment Schedule", s["h2"]))
    story.append(Paragraph(
        "Payment terms are: ten percent (10%) deposit upon Purchase Order issuance; eighty percent (80%) upon "
        "delivery to the jobsite; and ten percent (10%) upon successful commissioning, all invoices payable "
        "net forty-five (45) days.",
        s["body"],
    ))

    # Page 3: Risk Allocation, Warranty, Exclusions
    story.append(PageBreak())
    story.append(Paragraph("4. Performance Guarantees, Warranty & General Conditions", s["h1"]))

    story.append(Paragraph("4.1 Liquidated Damages for Delay", s["h2"]))
    story.append(Paragraph(
        "Kestrel accepts liquidated damages for unexcused delivery delays at zero point five percent (0.5%) "
        "of the contract value per week of delay, subject to an aggregate cap of ten percent (10%) of the "
        "total Purchase Order price.",
        s["body"],
    ))

    story.append(Paragraph("4.2 Equipment Warranty", s["h2"]))
    story.append(Paragraph(
        "Kestrel provides a full twenty-four (24) month parts-and-labor warranty commencing on the date of "
        "system energization at Project Alpha.",
        s["body"],
    ))

    story.append(Paragraph("4.3 Jobsite Delay & Warehouse Storage", s["h2"]))
    story.append(Paragraph(
        "Should the jobsite not be ready to receive equipment on the agreed ship date, Kestrel provides sixty "
        "(60) calendar days of indoor conditioned storage free of charge. Thereafter, storage is billed at "
        "$1,500 per month.",
        s["body"],
    ))

    story.append(Paragraph("4.4 Order Cancellation", s["h2"]))
    story.append(Paragraph(
        "Prior to final assembly, Buyer may cancel for convenience subject to a cancellation fee of ten percent "
        "(10%) of the Purchase Order value.",
        s["body"],
    ))

    story.append(Paragraph("4.5 Change Order Labor & Material Rates", s["h2"]))
    story.append(Paragraph(
        "Authorized scope modifications after design freeze will be priced at $150 per hour for engineering "
        "and shop labor, plus a ten percent (10%) markup on direct materials.",
        s["body"],
    ))

    story.append(Paragraph("4.6 Clarifications & Exclusions", s["h2"]))
    for ex in [
        "Site offloading crane, housekeeping pads, and external conduit/cable terminations are by Buyer.",
        "Local electrical permits and utility inspection fees are excluded.",
        "Spare circuit breakers beyond the BOM are quoted separately upon request.",
    ]:
        story.append(Paragraph(f"• {ex}", s["bullet"]))

    _build_pdf(out_dir / "vendor_b_kestrel_electrics.pdf", story, "Kestrel Electrics Corp.", "KE-26-8841", accent)


def generate_vendor_c_ironclad(out_dir: Path) -> None:
    """Paper-lowest trap bid ($1,642,000) with worst commercial terms across 4 pages."""
    accent = colors.HexColor("#7b1f1f")
    s = _make_styles(accent, font_name="Times-Roman")
    story: list[Any] = []

    # Page 1: Cover Letter & Headline Price
    story.append(Paragraph("IRONCLAD SWITCHGEAR SYSTEMS PVT. LTD.", s["title"]))
    story.append(Paragraph(
        "Plot 18, Chakan Industrial Area Phase II, Pune 410501 | North America Export Desk | Ref: ISS/EXP/26/409",
        s["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.0, color=accent, spaceAfter=8))

    story.append(Paragraph("Date: 20 November 2026", s["body"]))
    story.append(Paragraph(
        "To: Project Alpha (synthetic data center) — Commercial Procurement<br/>"
        "Re: Techno-Commercial Offer for 480 V Switchgear Package (SWGR-480V)",
        s["body"],
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        "Dear Sirs,<br/><br/>"
        "Thank you for inviting Ironclad Switchgear Systems Pvt. Ltd. (\"Vendor\") to quote for Project Alpha. "
        "We are pleased to present our most competitive lump-sum equipment offer for our IC-480V-MK4 Series "
        "metal-enclosed drawout switchgear. This offer is strictly governed by our Standard Export General "
        "Conditions of Sale enclosed on Pages 3 and 4.",
        s["body"],
    ))

    story.append(Paragraph("1. Summary of Quoted Equipment Prices", s["h1"]))
    bom_rows = [
        ["Sl.", "Equipment Designation", "Qty", "Ex-Works Price (USD)"],
        ["1", "IC-480V-MK4 4000A 480V Main-Tie-Main Switchgear Assembly (65kAIC)", "2", "$1,150,000"],
        ["2", "IC-480V-MK4 2500A Distribution Switchgear Lineups", "2", "$432,000"],
        ["3", "Standard Routine Factory Tests & Export Seaworthy Packing", "1 Lot", "$60,000"],
        [Paragraph("<b>TOTAL</b>", s["cell_bold"]),
         Paragraph("<b>Total Base Equipment Price (Ex-Works / FOB Factory)</b>", s["cell_bold"]),
         "",
         Paragraph("<b>$1,642,000</b>", s["cell_bold"])],
    ]
    story.append(_styled_table(bom_rows, [0.5 * inch, 4.5 * inch, 0.7 * inch, 1.5 * inch], accent, s))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Quoted Base Price: USD 1,642,000 (One Million Six Hundred Forty-Two Thousand US Dollars), exclusive "
        "of ocean/inland freight, customs clearance, site commissioning, and metal price variations per Page 3.",
        s["body"],
    ))

    # Page 2: Technical Summary & Schedule
    story.append(PageBreak())
    story.append(Paragraph("2. Technical Summary & Manufacturing Schedule", s["h1"]))
    story.append(Paragraph(
        "Our IC-480V-MK4 assemblies are built to UL 1558 / IEC 61439 dual compliance, rated 480V, 60 Hz, with "
        "electrolytic copper busbars and withdrawable air circuit breakers. Routine factory tests will be "
        "conducted at our Pune works prior to crating.",
        s["body"],
    ))

    story.append(Paragraph("2.1 Delivery Lead Time", s["h2"]))
    story.append(Paragraph(
        "Manufacturing and factory dispatch lead time is forty-four (44) to fifty (50) weeks after approved "
        "drawings (specifically, from the date of Vendor's receipt of Buyer's unconditional written approval of "
        "final GA and schematic drawings, plus clearance of the advance deposit). Engineering submittal "
        "preparation and Buyer review cycles are excluded from the manufacturing period.",
        s["body"],
    ))

    story.append(Paragraph("2.2 Validity of Offer", s["h2"]))
    story.append(Paragraph(
        "Due to prevailing volatility in global commodity and shipping markets, this quotation is valid for "
        "thirty (30) calendar days only from the date of issue (expiring December 20, 2026), after which all "
        "prices and delivery slots automatically lapse and require formal requotation.",
        s["body"],
    ))

    story.append(Paragraph("2.3 Startup & Commissioning Services (Excluded)", s["h2"]))
    story.append(Paragraph(
        "Site erection, testing, startup, and commissioning are strictly excluded from the base equipment price. "
        "If requested by Buyer, Vendor can depute a commissioning specialist on a per-diem basis at $2,800 per "
        "day plus round-trip business airfare, visa, lodging, and local transport.",
        s["body"],
    ))

    # Page 3: Commercial Terms & Escalation
    story.append(PageBreak())
    story.append(Paragraph("3. Commercial Terms & Export Conditions", s["h1"]))

    story.append(Paragraph("3.1 Delivery Basis & Freight", s["h2"]))
    story.append(Paragraph(
        "All equipment is quoted FOB Factory (Pune Works); freight is excluded. Risk of loss transfers to "
        "Buyer upon readiness for loading at Vendor's factory gate. Ocean shipping, marine insurance, port "
        "handling, and US inland transport are entirely for Buyer's account.",
        s["body"],
    ))

    story.append(Paragraph("3.2 Payment Terms", s["h2"]))
    story.append(Paragraph(
        "Payment shall be by irrevocable wire transfer in USD: thirty percent (30%) advance deposit with "
        "Purchase Order; sixty percent (60%) payable prior to factory dispatch against proforma invoice; "
        "and ten percent (10%) payable net fifteen (15) days from bill of lading date.",
        s["body"],
    ))

    story.append(Paragraph("3.3 Raw Material Price Variation / Escalation", s["h2"]))
    story.append(Paragraph(
        "Quoted prices are subject to uncapped commodity price escalation until shipment based on the LME "
        "Copper and HRC Steel benchmark indices. Price variation applies to forty-five percent (45%) of the "
        "total contract value with zero percent (0%) deadband trigger and no upper cap or ceiling whatsoever. "
        "Final escalation adjustment shall be invoiced prior to factory release.",
        s["body"],
    ))

    story.append(Paragraph("3.4 Tariffs, Duties and Statutory Levies", s["h2"]))
    story.append(Paragraph(
        "All US import tariffs, Section 301/232 duties, anti-dumping levies, and customs brokerage fees—whether "
        "currently enacted or introduced after quotation date—shall be passed through to and paid by Buyer.",
        s["body"],
    ))

    story.append(Paragraph("3.5 Storage & Demurrage", s["h2"]))
    story.append(Paragraph(
        "Buyer must arrange pickup within fourteen (14) calendar days of Vendor's Notice of Readiness for "
        "Dispatch. Thereafter, factory storage and insurance charges shall accrue at one point five percent "
        "(1.5%) of the total order value per month (or fraction thereof).",
        s["body"],
    ))

    # Page 4: General Conditions of Sale (LDs excluded, Warranty from shipment, Cancellation, CO rates)
    story.append(PageBreak())
    story.append(Paragraph("4. Standard General Conditions of Sale", s["h1"]))

    story.append(Paragraph("4.1 Exclusion of Liquidated Damages", s["h2"]))
    story.append(Paragraph(
        "Delivery schedules are good-faith estimates only and time is not of the essence. Vendor expressly "
        "excludes all liquidated damages, delay penalties, back-charges, and consequential or indirect damages "
        "of any nature arising from late delivery.",
        s["body"],
    ))

    story.append(Paragraph("4.2 Limited Mechanical Warranty", s["h2"]))
    story.append(Paragraph(
        "Vendor warrants the equipment to be free from manufacturing defects for twelve (12) months from "
        "shipment (date of factory bill of lading). Repair or replacement is strictly Ex-Works Pune; field "
        "removal and reinstallation labor are excluded.",
        s["body"],
    ))

    story.append(Paragraph("4.3 Order Cancellation", s["h2"]))
    story.append(Paragraph(
        "Orders are non-cancellable once engineering commences. If Buyer nevertheless elects to cancel, a "
        "minimum cancellation fee of thirty-five percent (35%) of the contract price shall be immediately due.",
        s["body"],
    ))

    story.append(Paragraph("4.4 Engineering & Shop Change Order Rates", s["h2"]))
    story.append(Paragraph(
        "Any technical modifications after Purchase Order acceptance shall be charged at $245 per hour for "
        "engineering/manufacturing labor plus a twenty-five percent (25%) markup on materials.",
        s["body"],
    ))

    story.append(Paragraph("4.5 General Exclusions", s["h2"]))
    for ex in [
        "Freight, marine insurance, import customs duties, and drayage are excluded.",
        "On-site commissioning, NETA testing, and field supervision are excluded.",
        "Spare parts, special lifting beams, and seismic anchor kits are excluded.",
    ]:
        story.append(Paragraph(f"• {ex}", s["bullet"]))

    story.append(Spacer(1, 10))
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#999999"), spaceAfter=5))
    story.append(Paragraph(
        "Note A: In the event of conflict between Buyer's Purchase Order terms and these General Conditions of "
        "Sale, Vendor's General Conditions on Pages 3 and 4 shall prevail in all respects.",
        s["footnote"],
    ))

    _build_pdf(out_dir / "vendor_c_ironclad_power.pdf", story, "Ironclad Switchgear Systems Pvt. Ltd.", "ISS/EXP/26/409", accent)


def generate_vendor_d_solstice(out_dir: Path) -> None:
    """Higher base price ($1,865,000), SILENT on liquidated_damages and storage."""
    accent = colors.HexColor("#4a3b6b")
    s = _make_styles(accent)
    story: list[Any] = []

    # Page 1: Cover & Pricing
    story.append(Paragraph("SOLSTICE GRID TECHNOLOGIES INC.", s["title"]))
    story.append(Paragraph(
        "1900 Westview Drive, Austin, TX 78758 | Commercial Bid Desk | Proposal ID: SGT-2026-SW480",
        s["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.0, color=accent, spaceAfter=8))

    story.append(Paragraph("Date: November 20, 2026", s["body"]))
    story.append(Paragraph(
        "Client: Project Alpha (synthetic data center)<br/>"
        "Package: SWGR-480V — 480 V Metal-Enclosed Switchgear",
        s["body"],
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        "Solstice Grid Technologies Inc. appreciates the opportunity to quote our SG-480X switchgear platform "
        "for Project Alpha. Our Austin manufacturing plant provides domestic fabrication, rigorous quality "
        "assurance, and dedicated commissioning engineers.",
        s["body"],
    ))

    story.append(Paragraph("1. Pricing Breakdown", s["h1"]))
    bom_rows = [
        ["Item", "Description", "Qty", "Price (USD)"],
        ["A", "SG-480X 4000A 480V Main-Tie-Main Switchgear Lineup", "2", "$1,295,000"],
        ["B", "SG-480X 2500A Distribution Switchgear Sections", "2", "$435,000"],
        ["C", "Engineering Submittals & Factory Acceptance Testing", "1 Lot", "$60,000"],
        ["D", "On-Site Startup & Commissioning Package (Included)", "1 Lot", "$75,000"],
        [Paragraph("<b>TOTAL</b>", s["cell_bold"]),
         Paragraph("<b>Total Quoted Price (USD)</b>", s["cell_bold"]),
         "",
         Paragraph("<b>$1,865,000</b>", s["cell_bold"])],
    ]
    story.append(_styled_table(bom_rows, [0.55 * inch, 4.45 * inch, 0.7 * inch, 1.5 * inch], accent, s))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Total Base Price: $1,865,000 USD (One Million Eight Hundred Sixty-Five Thousand US Dollars).",
        s["body"],
    ))

    story.append(Paragraph("2. Technical Summary", s["h1"]))
    story.append(Paragraph(
        "SG-480X lineups meet UL 1558 and IEEE C37.20.1 standards, featuring silver-plated copper busbars, "
        "65kAIC short-circuit rating, infrared viewing windows, and factory-installed power quality meters. "
        "Startup and commissioning by Solstice field service technicians is included in the lump-sum price.",
        s["body"],
    ))

    # Page 2: Commercial Terms (NOTE: Deliberately SILENT on liquidated_damages and storage!)
    story.append(PageBreak())
    story.append(Paragraph("3. Commercial Terms & Conditions", s["h1"]))

    story.append(Paragraph("3.1 Offer Validity", s["h2"]))
    story.append(Paragraph(
        "This proposal remains valid for sixty (60) days from November 20, 2026 (through January 19, 2027).",
        s["body"],
    ))

    story.append(Paragraph("3.2 Lead Time", s["h2"]))
    story.append(Paragraph(
        "Standard production lead time is thirty-four (34) to thirty-eight (38) weeks ARO (after receipt of "
        "Purchase Order).",
        s["body"],
    ))

    story.append(Paragraph("3.3 Delivery & Freight", s["h2"]))
    story.append(Paragraph(
        "Pricing is FOB Destination (Project Alpha site) with domestic overland freight included.",
        s["body"],
    ))

    story.append(Paragraph("3.4 Payment Schedule", s["h2"]))
    story.append(Paragraph(
        "Terms of payment: twenty percent (20%) deposit upon Purchase Order; seventy percent (70%) upon "
        "factory shipment; and ten percent (10%) net thirty (30) days after delivery.",
        s["body"],
    ))

    story.append(Paragraph("3.5 Metals Escalation Clause", s["h2"]))
    story.append(Paragraph(
        "Price escalation tied to the Copper and Steel producer price index applies to twenty-five percent "
        "(25%) of the base contract price through shipment, only for index increases exceeding a two percent "
        "(2%) trigger, and is capped at a maximum of four percent (4%) of the base contract price.",
        s["body"],
    ))

    story.append(Paragraph("3.6 Duties and Tariffs", s["h2"]))
    story.append(Paragraph(
        "All SG-480X enclosures and bus assemblies are domestically fabricated; no import tariff pass-through "
        "applies to this quotation.",
        s["body"],
    ))

    # Page 3: Warranty, Cancellation, CO Rates, Exclusions (still NO mention of LDs or storage!)
    story.append(PageBreak())
    story.append(Paragraph("4. Warranty, Modifications & Exclusions", s["h1"]))

    story.append(Paragraph("4.1 Equipment Warranty", s["h2"]))
    story.append(Paragraph(
        "Solstice warrants the SG-480X equipment against defects in material and workmanship for eighteen (18) "
        "months from delivery to the project site.",
        s["body"],
    ))

    story.append(Paragraph("4.2 Cancellation Policy", s["h2"]))
    story.append(Paragraph(
        "Buyer may cancel this Purchase Order upon written notice subject to a fifteen percent (15%) "
        "cancellation fee applied to the total order value.",
        s["body"],
    ))

    story.append(Paragraph("4.3 Change Orders", s["h2"]))
    story.append(Paragraph(
        "Customer-requested changes after submittal approval are billed at $195 per hour for engineering and "
        "fabrication labor plus a fifteen percent (15%) material markup.",
        s["body"],
    ))

    story.append(Paragraph("4.4 Clarifications & Exclusions", s["h2"]))
    for ex in [
        "Offloading, rigging, and final anchoring to concrete pads are by Buyer's electrical contractor.",
        "Third-party arc-flash study and NETA field acceptance testing are excluded.",
        "Applicable state and local sales taxes are excluded and will be billed as required by law.",
    ]:
        story.append(Paragraph(f"• {ex}", s["bullet"]))

    _build_pdf(out_dir / "vendor_d_solstice_grid.pdf", story, "Solstice Grid Technologies Inc.", "SGT-2026-SW480", accent)


# ---------------------------------------------------------------------------
# Package 2: data/chillers_hq (HELD-OUT package, 3 quotes, distinct layouts)
# ---------------------------------------------------------------------------

def build_chillers_context() -> dict[str, Any]:
    return {
        "package_id": "CHLR-HQ-01",
        "project": "Northgate Campus Central Plant (synthetic headquarters)",
        "equipment_class": "chiller",
        "currency": "USD",
        "quote_date": "2026-11-10",
        "expected_award_date": "2026-12-15",
        "award_date_latest": "2027-01-25",
        "need_on_site_date": "2027-09-15",
        "energization_date": "2027-12-01",
        "delay_cost_per_week": 65000,
        "assumptions": {
            "commodity_share": {"copper": 0.14, "steel": 0.18},
            "commodity_annual_vol": {"copper": 0.24, "steel": 0.18},
            "commodity_annual_drift": {"copper": 0.04, "steel": 0.02},
            "requote_uplift_pct": [0.02, 0.06],
            "freight_pct_if_excluded": [0.015, 0.035],
            "cost_of_capital_annual": 0.09,
            "warranty_value_pct_per_year": 0.015,
            "cancel_probability": 0.03,
            "tariff_change_probability": 0.25,
            "tariff_change_pct": [0.05, 0.15],
            "imported_share": 0.35,
            "site_not_ready_probability": 0.3,
            "site_not_ready_months": [1, 4],
            "change_order_hours_expected": [100, 320],
        },
    }


def generate_chiller_1_borealis(out_dir: Path) -> None:
    """Clean winner ($2,210,000). Tabular Commercial Matrix layout; storage ONLY in Footnote †."""
    accent = colors.HexColor("#0e4d64")
    s = _make_styles(accent)
    story: list[Any] = []

    # Page 1: Executive Proposal Summary & Equipment Schedule
    story.append(Paragraph("BOREALIS THERMAL SYSTEMS INC.", s["title"]))
    story.append(Paragraph(
        "710 Harbor Industrial Way, Milwaukee, WI 53204 | Central Plant Solutions | Quote Ref: BTS-CH-2026-301",
        s["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.0, color=accent, spaceAfter=8))

    story.append(Paragraph("Issue Date: November 10, 2026  |  Project: Northgate Campus Central Plant (synthetic headquarters)", s["body"]))
    story.append(Paragraph(
        "Borealis Thermal Systems Inc. submits this turnkey equipment proposal for three (3) BT-1200W "
        "magnetic-bearing water-cooled centrifugal chillers (1,200 tons nominal each, R-1234ze refrigerant) "
        "engineered for high part-load efficiency.",
        s["body"],
    ))

    story.append(Paragraph("Schedule of Values", s["h1"]))
    sov_rows = [
        ["Tag", "Model & Capacity", "Qty", "Extended (USD)"],
        ["CH-1..3", "BT-1200W Water-Cooled Centrifugal Chiller, 1,200 RT, VFD Included", "3", "$2,040,000"],
        ["TST-01", "AHRI 550/590 Witnessed Factory Performance Run-Test (1 Unit)", "1", "$65,000"],
        ["COM-01", "Factory Startup, Refrigerant Trim & Commissioning Package (Included)", "1 Lot", "$105,000"],
        [Paragraph("<b>SUM</b>", s["cell_bold"]),
         Paragraph("<b>Total Lump-Sum Proposal Price (USD)</b>", s["cell_bold"]),
         "",
         Paragraph("<b>$2,210,000</b>", s["cell_bold"])],
    ]
    story.append(_styled_table(sov_rows, [0.75 * inch, 4.35 * inch, 0.6 * inch, 1.5 * inch], accent, s))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Total Contract Price: USD $2,210,000 (Two Million Two Hundred Ten Thousand US Dollars), inclusive "
        "of freight to site and factory-authorized startup and commissioning.",
        s["body"],
    ))

    # Page 2: Commercial Matrix (Tables instead of prose!)
    story.append(PageBreak())
    story.append(Paragraph("Commercial Terms Matrix", s["h1"]))
    story.append(Paragraph(
        "The following schedule summarizes all binding commercial terms governing Quote Ref BTS-CH-2026-301:",
        s["body"],
    ))

    matrix_rows = [
        ["Commercial Term", "Binding Condition"],
        ["Proposal Validity", "Firm for ninety (90) calendar days from November 10, 2026 (through February 8, 2027)."],
        ["Production Lead Time", "Twenty-six (26) to thirty (30) weeks ARO (after receipt of Purchase Order)."],
        ["Delivery / Incoterm", "DDP (Delivered Duty Paid) Northgate Campus jobsite; heavy-haul freight and transit insurance included."],
        ["Payment Milestones", "10% deposit with PO; 80% upon delivery to jobsite; 10% retention net forty-five (45) days after commissioning."],
        ["Metals Escalation", "Applies to 20% of base price tied to CRU Steel & Copper index through delivery; 4% trigger deadband; hard cap of 2.5%."],
        ["Import Tariffs", "All customs duties and tariffs are absorbed by Borealis; no tariff pass-through applies."],
        ["Schedule Liquidated Damages", "0.5% of delayed equipment value per full week of unexcused delay, capped at 10% of total contract value."],
        ["Warranty Coverage", "Twenty-four (24) months parts and labor commencing upon substantial completion of the central plant."],
        ["Startup & Commissioning", "Included in lump-sum price (factory technicians for pre-start inspection, initial run, and controls handoff)."],
        ["Cancellation Terms", "12% cancellation fee if terminated for Buyer convenience prior to shipment."],
        ["Change Order Schedule", "Authorized post-release modifications billed at $165 per hour labor plus 10% material markup."],
    ]
    story.append(_styled_table(matrix_rows, [1.9 * inch, 5.3 * inch], accent, s))

    # Page 3: Technical Notes, Exclusions, and Footnote-only Storage Term
    story.append(PageBreak())
    story.append(Paragraph("Technical Notes & Scope Boundaries", s["h1"]))
    for item in [
        "Evaporator and condenser vessels are ASME Section VIII stamped for 300 psig working pressure.",
        "Harmonic filters compliant with IEEE 519 are factory-mounted on each unit VFD cabinet.",
        "Rigging from flatbed onto central plant housekeeping pads and chilled/condenser water piping are by Buyer.",
        "Glycol fill, chemical water treatment, and building automation wiring beyond chiller panel are excluded.",
        "Delivery readiness and yard holding are governed by Footnote † below.",
    ]:
        story.append(Paragraph(f"• {item}", s["bullet"]))

    story.append(Spacer(1, 20))
    story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#888888"), spaceAfter=6))
    story.append(Paragraph("Footnotes", s["h2"]))
    story.append(Paragraph(
        "† Yard Storage & Holding Policy: If the central plant is not ready to accept delivery on the "
        "scheduled ship date, Borealis will store completed chillers in our climate-protected Milwaukee "
        "warehouse for forty-five (45) calendar days at zero cost; thereafter a storage fee of $2,200 per "
        "month shall be invoiced until dispatch.",
        s["footnote"],
    ))

    _build_pdf(out_dir / "chiller_1_borealis_thermal.pdf", story, "Borealis Thermal Systems Inc.", "BTS-CH-2026-301", accent)


def generate_chiller_2_veridian(out_dir: Path) -> None:
    """Paper-lowest trap bid ($2,145,000). EMAIL-STYLE format + Commercial Rider."""
    accent = colors.HexColor("#333333")
    s = _make_styles(accent, font_name="Helvetica")
    story: list[Any] = []

    # Page 1: Email Header & Body
    story.append(Paragraph("EMAIL COMMERCIAL OFFER — VERIDIAN INDUSTRIAL COOLING LTD.", s["title"]))
    story.append(HRFlowable(width="100%", thickness=0.8, color=accent, spaceAfter=6))

    email_hdr = [
        ["From:", "Rajesh Kulkarni <rkulkarni@veridiancooling.example> — VP Commercial Sales"],
        ["To:", "Central Plant Procurement <bids@northgatecampus.example>"],
        ["Date:", "Tue, 10 Nov 2026 14:22:09 -0500"],
        ["Subject:", "Commercial Offer: Northgate Campus Chillers (Package CHLR-HQ-01) — Model VC-950C"],
        ["Quote Ref:", "VIC-EM-2026-994"],
    ]
    story.append(_styled_table(email_hdr, [0.95 * inch, 6.25 * inch], accent, s, header=False))
    story.append(Spacer(1, 8))

    story.append(Paragraph("Hi Procurement Team,", s["body"]))
    story.append(Paragraph(
        "Following up on our technical review call, please find below Veridian Industrial Cooling Ltd.'s "
        "sharpened commercial offer for the three (3) VC-950C water-cooled twin-screw chiller packages "
        "(1,200 RT each) for Northgate Campus Central Plant.",
        s["body"],
    ))
    story.append(Paragraph(
        "<b>Pricing:</b> We have sharpened our pencil to offer a total lump-sum base price of <b>$2,145,000 USD</b> "
        "(Two Million One Hundred Forty-Five Thousand US Dollars) for the three chiller units, factory run-test "
        "certificates, and standard export crating. Please note this price is <b>EXW Factory</b> (Monterrey plant), "
        "meaning freight, heavy-haul transport, and insurance are excluded and arranged by Buyer.",
        s["body"],
    ))
    story.append(Paragraph(
        "<b>Validity & Schedule:</b> Because our compressor casting slots are filling rapidly, this offer is valid "
        "for twenty-one (21) calendar days only (through December 1, 2026). Current factory lead time is "
        "thirty-eight (38) to forty-four (44) weeks after approved drawings (clock starts upon our receipt of "
        "final signed submittal approval and the initial deposit).",
        s["body"],
    ))
    story.append(Paragraph(
        "<b>Startup Note:</b> On-site startup and commissioning are excluded from the $2,145,000 price. We can "
        "provide a factory commissioning technician on a T&M basis at $3,200 per day plus travel expenses.",
        s["body"],
    ))
    story.append(Paragraph(
        "Please review our standard Commercial Rider attached below (Page 2), which forms an integral part of "
        "this quotation. Happy to jump on a call to finalize the PO this month.<br/><br/>"
        "Best regards,<br/>Rajesh Kulkarni | Veridian Industrial Cooling Ltd.",
        s["body"],
    ))

    # Page 2: Attached Commercial Rider
    story.append(PageBreak())
    story.append(Paragraph("ATTACHMENT A: VERIDIAN COMMERCIAL RIDER (REF: VIC-EM-2026-994)", s["h1"]))

    clauses = [
        ("1. Payment Terms:",
         "Thirty percent (30%) non-refundable deposit with Purchase Order; sixty percent (60%) prior to factory "
         "release; and ten percent (10%) payable net fifteen (15) days from shipment date."),
        ("2. Metals Escalation (Uncapped):",
         "Equipment pricing is subject to uncapped escalation until shipment tied to LME Metals & HRC Steel "
         "indices. Escalation applies to forty percent (40%) of the base contract price with a zero percent "
         "(0%) trigger threshold and no cap or ceiling."),
        ("3. Tariffs & Cross-Border Duties:",
         "Any new or increased US import tariffs, border adjustment taxes, or customs duties levied on units "
         "or sub-assemblies shall be passed through to Buyer at actual cost."),
        ("4. Delay Liability / Liquidated Damages:",
         "Veridian expressly excludes all liquidated damages, delay penalties, and consequential damages. "
         "Delivery dates are non-binding estimates."),
        ("5. Equipment Warranty:",
         "Standard limited warranty is twelve (12) months from shipment (factory bill of lading date), covering "
         "replacement parts EXW Factory only."),
        ("6. Holding & Storage Fees:",
         "Units not picked up within ten (10) calendar days of readiness notice incur storage charges of $7,500 "
         "per month (prorated weekly)."),
        ("7. Cancellation:",
         "Cancellation by Buyer after order acknowledgement incurs a thirty percent (30%) cancellation fee."),
        ("8. Change Order Rates:",
         "Engineering or fabrication changes requested after PO are billed at $235 per hour plus a twenty-two "
         "percent (22%) material markup."),
    ]
    for title, text in clauses:
        story.append(Paragraph(f"<b>{title}</b> {text}", s["body"]))

    story.append(Spacer(1, 8))
    story.append(Paragraph("Exclusions Summary", s["h2"]))
    for ex in [
        "Freight, rigging, cranes, customs brokerage, and transit insurance are excluded.",
        "Site startup, commissioning, and refrigerant field charging are excluded.",
        "Sound attenuation enclosures and seismic spring isolators are excluded.",
    ]:
        story.append(Paragraph(f"• {ex}", s["bullet"]))

    _build_pdf(out_dir / "chiller_2_veridian_cooling.pdf", story, "Veridian Industrial Cooling Ltd.", "VIC-EM-2026-994", accent)


def generate_chiller_3_alpenglow(out_dir: Path) -> None:
    """Higher price ($2,340,000), Div 23 Bid Book, SILENT on storage & cancellation, AMBIGUOUS on warranty."""
    accent = colors.HexColor("#5c3a21")
    s = _make_styles(accent, font_name="Times-Roman")
    story: list[Any] = []

    # Page 1: Division 23 Mechanical Bid Form
    story.append(Paragraph("ALPENGLOW MECHANICAL & HVAC CORP.", s["title"]))
    story.append(Paragraph(
        "2250 Summit Parkway, Denver, CO 80216 | Division 23 Heavy Mechanical | Bid No. AMH-26-D23-07",
        s["subtitle"],
    ))
    story.append(HRFlowable(width="100%", thickness=1.0, color=accent, spaceAfter=8))

    story.append(Paragraph("Bid Date: November 10, 2026  |  Specification Section: 23 64 16 (Water-Cooled Chillers)", s["body"]))
    story.append(Paragraph("Project: Northgate Campus Central Plant (synthetic headquarters) — Package CHLR-HQ-01", s["body"]))
    story.append(Spacer(1, 4))

    story.append(Paragraph("Section A — Lump-Sum Bid Form", s["h1"]))
    bid_rows = [
        ["Bid Item", "Equipment / Service Description", "Amount (USD)"],
        ["Base Bid", "Three (3) AG-1100W 1,200-Ton Water-Cooled Centrifugal Chillers w/ VFDs", "$2,190,000"],
        ["Testing", "Factory AHRI Performance Verification & Controls Integration Test", "$58,000"],
        ["Field", "On-Site Startup, Commissioning & Owner Training (Included)", "$92,000"],
        [Paragraph("<b>TOTAL BID</b>", s["cell_bold"]),
         Paragraph("<b>Total Lump-Sum Bid Price (USD)</b>", s["cell_bold"]),
         Paragraph("<b>$2,340,000</b>", s["cell_bold"])],
    ]
    story.append(_styled_table(bid_rows, [1.1 * inch, 4.6 * inch, 1.5 * inch], accent, s))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Alpenglow Mechanical & HVAC Corp. proposes to furnish the AG-1100W water-cooled chiller plant "
        "described above for the total lump-sum base price of $2,340,000 USD (Two Million Three Hundred "
        "Forty Thousand US Dollars). Factory startup and commissioning are included in the bid price.",
        s["body"],
    ))

    # Page 2: Numbered Legal Clauses §1 - §7 (Deliberately SILENT on storage and cancellation!)
    story.append(PageBreak())
    story.append(Paragraph("Section B — Commercial Stipulations & Legal Provisions", s["h1"]))

    legal_clauses = [
        ("§1. Bid Validity.",
         "This bid shall remain firm for acceptance for sixty (60) calendar days from November 10, 2026 "
         "(expiring January 9, 2027)."),
        ("§2. Delivery Schedule.",
         "Estimated manufacturing lead time is thirty (30) to thirty-four (34) weeks ARO (after receipt of "
         "Purchase Order)."),
        ("§3. Freight & Title Transfer.",
         "Equipment is furnished FOB Destination (Northgate Campus Central Plant), with flatbed freight "
         "and transit insurance included."),
        ("§4. Payment Terms.",
         "Twenty percent (20%) mobilization deposit upon Purchase Order; seventy percent (70%) upon delivery "
         "to jobsite; and ten percent (10%) net thirty (30) days after delivery."),
        ("§5. Commodity Escalation.",
         "Escalation indexed to the Steel & Copper Index applies to twenty-five percent (25%) of base price "
         "through shipment, subject to a two percent (2%) deadband trigger and a maximum cap of five percent "
         "(5%) of total contract value."),
        ("§6. Equipment Warranty (See Addendum Note B).",
         "Alpenglow warrants the AG-1100W chillers against defects in material and workmanship for eighteen (18) "
         "months from substantial completion of the central plant."),
        ("§7. Liquidated Damages.",
         "For unexcused late delivery beyond a ten (10) day grace period, Seller accepts liquidated damages at "
         "zero point two five percent (0.25%) per week of delay, up to an aggregate cap of five percent (5%) "
         "of the delayed equipment price."),
        ("§8. Import Tariffs.",
         "Any newly enacted or increased import tariffs or duties on foreign-sourced compressors or VFD "
         "semiconductors imposed after November 10, 2026 shall be reimbursed by Buyer at documented cost."),
        ("§9. Change Order Rates.",
         "Post-award engineering or shop modifications shall be billed at $190 per hour labor plus a fifteen "
         "percent (15%) markup on materials."),
    ]
    for heading, body in legal_clauses:
        story.append(Paragraph(f"<b>{heading}</b> {body}", s["body"]))

    # Page 3: Clarifications & Contradictory Addendum Note B
    story.append(PageBreak())
    story.append(Paragraph("Section C — Clarifications, Exclusions & Addendum Notes", s["h1"]))
    for ex in [
        "Crane offloading, rigging into mechanical room, and isolation pad installation are by Buyer.",
        "Chilled water and condenser water piping, valves, and electrical feeder wiring are excluded.",
        "Temporary cooling or rental chillers during construction are excluded.",
    ]:
        story.append(Paragraph(f"• {ex}", s["bullet"]))

    story.append(Spacer(1, 14))
    addendum_tbl = _styled_table(
        [
            ["ADDENDUM NOTES (SUPERSEDING CLARIFICATIONS)"],
            ["Addendum Note A: Refrigerant R-1234ze factory holding charge is included; final trim charge is performed during included commissioning."],
            ["Addendum Note B (Warranty Commencement): Notwithstanding §6 above, under Alpenglow's corporate underwriting rules, the equipment warranty period is strictly limited to twelve (12) months commencing upon factory shipment (bill of lading date), with no extension to substantial completion."],
        ],
        [7.2 * inch],
        accent,
        s,
        header=True,
    )
    story.append(addendum_tbl)

    _build_pdf(out_dir / "chiller_3_alpenglow_hvac.pdf", story, "Alpenglow Mechanical & HVAC Corp.", "AMH-26-D23-07", accent)


# ---------------------------------------------------------------------------
# Lead time history CSV (~420 synthetic orders, 2022-01..2026-10)
# ---------------------------------------------------------------------------

def generate_lead_time_history(csv_path: Path, seed: int = 202604) -> int:
    rng = random.Random(seed)

    # Class parameters: (quoted_min, quoted_max, base_log_mu, base_log_sigma)
    class_cfg = {
        "switchgear":  (28, 48, 0.13, 0.14),
        "chiller":     (24, 42, 0.10, 0.12),
        "generator":   (32, 56, 0.15, 0.15),
        "transformer": (40, 72, 0.21, 0.19),  # worst slip & heaviest right tail
        "ups":         (18, 34, 0.08, 0.11),
    }
    tier_shift = {"tier1": -0.04, "tier2": 0.00, "tier3": 0.07}
    tiers = ["tier1", "tier2", "tier3"]
    tier_weights = [0.35, 0.45, 0.20]

    start_date = dt.date(2022, 1, 1)
    end_date = dt.date(2026, 10, 31)
    total_days = (end_date - start_date).days

    rows: list[dict[str, Any]] = []
    idx = 1
    orders_per_class = 84  # 84 * 5 = 420 orders

    for eq_class, (q_min, q_max, mu, sigma) in class_cfg.items():
        for _ in range(orders_per_class):
            order_dt = start_date + dt.timedelta(days=rng.randint(0, total_days))
            # Slips easing slightly in recent years: 2022 (+0.06) -> 2026 (-0.02)
            year_frac = (order_dt - start_date).days / max(1, total_days)
            time_effect = 0.06 - 0.08 * year_frac

            tier = rng.choices(tiers, weights=tier_weights, k=1)[0]
            quoted = rng.randint(q_min, q_max)

            # Lognormal ratio for realistic right tail
            raw_ratio = math.exp(rng.gauss(mu + tier_shift[tier] + time_effect, sigma))
            # Occasional extreme supply-chain tail event (3% chance)
            if rng.random() < 0.03:
                raw_ratio *= rng.uniform(1.15, 1.35)
            # Clamp to plausible bounds
            ratio = max(0.92, min(2.15, raw_ratio))
            actual = max(1, int(round(quoted * ratio)))

            rows.append({
                "order_id": f"ORD-{idx:04d}",
                "equipment_class": eq_class,
                "vendor_tier": tier,
                "quoted_weeks": quoted,
                "actual_weeks": actual,
                "order_date": order_dt.isoformat(),
            })
            idx += 1

    # Sort chronologically by order_date for cleanliness
    rows.sort(key=lambda r: (r["order_date"], r["order_id"]))

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["order_id", "equipment_class", "vendor_tier", "quoted_weeks", "actual_weeks", "order_date"],
        )
        writer.writeheader()
        writer.writerows(rows)

    return len(rows)


def main() -> None:
    sw_dir = DATA_DIR / "switchgear_480v"
    sw_dir.mkdir(parents=True, exist_ok=True)
    (sw_dir / "context.json").write_text(
        json.dumps(build_switchgear_context(), indent=2) + "\n", encoding="utf-8"
    )
    generate_vendor_a_meridian(sw_dir)
    generate_vendor_b_kestrel(sw_dir)
    generate_vendor_c_ironclad(sw_dir)
    generate_vendor_d_solstice(sw_dir)

    ch_dir = DATA_DIR / "chillers_hq"
    ch_dir.mkdir(parents=True, exist_ok=True)
    (ch_dir / "context.json").write_text(
        json.dumps(build_chillers_context(), indent=2) + "\n", encoding="utf-8"
    )
    generate_chiller_1_borealis(ch_dir)
    generate_chiller_2_veridian(ch_dir)
    generate_chiller_3_alpenglow(ch_dir)

    n_rows = generate_lead_time_history(DATA_DIR / "lead_time_history.csv")
    print(f"Generated switchgear_480v (4 PDFs + context.json), chillers_hq (3 PDFs + context.json), and lead_time_history.csv ({n_rows} rows).")


if __name__ == "__main__":
    main()
