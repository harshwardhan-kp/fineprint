"""Offline unit tests for fineprint.docs (locate, number_supported, load_document)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fineprint.docs import Document, Page, load_document, locate, number_supported


def _make_doc(pages: list[str]) -> Document:
    return Document(
        doc_id="sample_quote.pdf",
        path="/fake/sample_quote.pdf",
        pages=tuple(Page(number=i + 1, text=t, lines=tuple(t.split("\n"))) for i, t in enumerate(pages)),
    )


def test_locate_exact_match() -> None:
    doc = _make_doc(
        [
            "Cover Sheet\nTotal Base Price: $1,420,000 USD",
            "General Conditions\nLiquidated damages are expressly excluded.",
        ]
    )
    ref = locate("Liquidated damages are expressly excluded.", doc)
    assert ref is not None
    assert ref.page == 2
    assert ref.line == 2
    assert ref.match == "exact"
    assert ref.match_score == 1.0


def test_locate_normalized_match_quotes_dashes_linebreaks() -> None:
    doc = _make_doc(
        [
            "Section 4 \u2014 Price Escala-\ntion\n"
            "Seller\u2019s pricing is subject to COMEX copper\nadjustment through shipment."
        ]
    )
    quote = "Section 4 - Price Escalation Seller's pricing is subject to COMEX copper adjustment through shipment."
    ref = locate(quote, doc)
    assert ref is not None
    assert ref.page == 1
    assert ref.line == 1
    assert ref.match == "normalized"
    assert ref.match_score >= 0.90


def test_locate_fuzzy_match_high_similarity() -> None:
    doc = _make_doc(
        [
            "Prices quoted herein shall remain firm and valid for thirty (30) calendar days from issue date."
        ]
    )
    # One small OCR/typo difference ("calender" vs "calendar") -> ratio well above 0.90
    ref = locate(
        "Prices quoted herein shall remain firm and valid for thirty (30) calender days from issue date.",
        doc,
    )
    assert ref is not None
    assert ref.match == "fuzzy"
    assert ref.match_score >= 0.90
    assert ref.page == 1


def test_locate_miss_for_fabricated_quote() -> None:
    doc = _make_doc(["Standard warranty is 12 months from date of shipment."])
    ref = locate("Liquidated damages are 0.5% per week capped at 10% of contract price.", doc)
    assert ref is None


def test_locate_empty_quote_returns_none() -> None:
    doc = _make_doc(["Some quote text."])
    assert locate("   ", doc) is None


@pytest.mark.parametrize(
    ("value", "quote"),
    [
        (1420000, "Total Lump Sum Base Price: $1,420,000.00 USD"),
        (30, "Quotation valid for thirty (30) days from date of issue."),
        (24, "Warranty period is twenty-four months from energization."),
        (0.005, "Liquidated damages at 0.5% per week of delay."),
        (0.5, "Liquidated damages at 0.5% per week of delay."),
        (0.005, "Liquidated damages at one-half of one percent per week."),
        (0.10, "Maximum LD cap of 10% of contract value."),
        (1200000, "Base price $1.2M FOB Factory."),
        (450000, "Option adder of $450k."),
        (185, "Change order labor billed at $185/hr."),
    ],
)
def test_number_supported_positive(value: float, quote: str) -> None:
    assert number_supported(value, quote) is True


@pytest.mark.parametrize(
    ("value", "quote"),
    [
        (60, "Quotation valid for thirty (30) days."),
        (0.05, "Escalation applies to 22% of base price with no cap."),
        (2000000, "Total Base Price: $1,420,000 USD."),
    ],
)
def test_number_supported_negative(value: float, quote: str) -> None:
    assert number_supported(value, quote) is False


def test_load_document_txt_formfeed_pages(tmp_path: Path) -> None:
    p = tmp_path / "quote.txt"
    p.write_text("Page one text\nLine two\fPage two text\nLine two p2", encoding="utf-8")
    doc = load_document(p)
    assert doc.doc_id == "quote.txt"
    assert len(doc.pages) == 2
    assert doc.pages[0].number == 1
    assert doc.pages[1].number == 2
    ref = locate("Line two p2", doc)
    assert ref is not None
    assert ref.page == 2
    assert ref.line == 2
