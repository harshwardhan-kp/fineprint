"""Document loading, quote verification (locate), and numeric claim verification."""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from fineprint.schema import SourceRef


@dataclass(frozen=True)
class Page:
    number: int  # 1-indexed
    text: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Document:
    doc_id: str
    path: str
    pages: tuple[Page, ...]

    @property
    def full_text(self) -> str:
        return "\n\n".join(f"--- PAGE {p.number} ---\n{p.text}" for p in self.pages)

    @property
    def total_chars(self) -> int:
        return sum(len(p.text) for p in self.pages)


def load_document(path: str | Path) -> Document:
    """Load a PDF, TXT, or MD file into 1-indexed pages and lines."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Document not found: {p}")

    suffix = p.suffix.lower()
    pages: list[Page] = []

    if suffix == ".pdf":
        reader = PdfReader(str(p))
        for idx, pdf_page in enumerate(reader.pages, start=1):
            raw = pdf_page.extract_text() or ""
            raw = raw.replace("\r\n", "\n").replace("\r", "\n")
            lines = tuple(raw.split("\n"))
            pages.append(Page(number=idx, text=raw, lines=lines))
    elif suffix in {".txt", ".md"}:
        raw = p.read_text(encoding="utf-8", errors="replace")
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        raw_pages = raw.split("\f") if "\f" in raw else [raw]
        for idx, chunk in enumerate(raw_pages, start=1):
            lines = tuple(chunk.split("\n"))
            pages.append(Page(number=idx, text=chunk, lines=lines))
    else:
        raise ValueError(f"Unsupported document extension '{suffix}' for {p}")

    return Document(doc_id=p.name, path=str(p), pages=tuple(pages))


_TRANSLATE_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u200b": "",
    }
)


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Normalize text for matching while mapping each normalized char back to raw index.

    Normalization:
    - unify curly quotes, dashes, nbsp
    - lowercase
    - drop hyphenated line breaks ("foo-\\nbar" -> "foobar")
    - collapse all whitespace (including newlines) to a single space
    """
    n = len(text)
    out_chars: list[str] = []
    idx_map: list[int] = []
    i = 0
    prev_space = True  # strip leading whitespace

    while i < n:
        ch = text[i].translate(_TRANSLATE_MAP)
        # Drop hyphenated line-breaks: "-\n" or "- \n" followed by a letter/digit
        if ch == "-" and i + 1 < n:
            j = i + 1
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] == "\n":
                j += 1
                while j < n and text[j] in " \t":
                    j += 1
                if j < n and text[j].isalnum():
                    i = j
                    continue

        if not ch:
            i += 1
            continue

        if ch.isspace():
            if not prev_space:
                out_chars.append(" ")
                idx_map.append(i)
                prev_space = True
        else:
            for c in ch.lower():
                out_chars.append(c)
                idx_map.append(i)
            prev_space = False
        i += 1

    # Strip trailing space
    if out_chars and out_chars[-1] == " ":
        out_chars.pop()
        idx_map.pop()

    return "".join(out_chars), idx_map


def _normalize(text: str) -> str:
    norm, _ = _normalize_with_map(text)
    return norm


def _char_offset_to_line(text: str, offset: int) -> int:
    """Return 1-indexed line number for a character offset in text."""
    return text.count("\n", 0, max(0, offset)) + 1


def _best_fuzzy_span(
    norm_quote: str, norm_page: str, threshold: float = 0.90
) -> tuple[float, int, int] | None:
    """Find best fuzzy match window in norm_page with SequenceMatcher ratio >= threshold."""
    qlen = len(norm_quote)
    plen = len(norm_page)
    if qlen < 6 or plen == 0:
        return None
    if plen <= qlen:
        ratio = difflib.SequenceMatcher(None, norm_quote, norm_page).ratio()
        return (ratio, 0, plen) if ratio >= threshold else None

    # Coarse scan over sliding windows using quick_ratio, then refine locally
    step = max(1, qlen // 12)
    candidates: list[tuple[float, int]] = []
    sm = difflib.SequenceMatcher(None, norm_quote, "")

    for start in range(0, max(1, plen - qlen + step), step):
        end = min(plen, start + qlen)
        window = norm_page[start:end]
        sm.set_seq2(window)
        if sm.real_quick_ratio() >= threshold - 0.05 and sm.quick_ratio() >= threshold - 0.05:
            candidates.append((sm.quick_ratio(), start))

    if not candidates:
        return None

    # Take top 8 candidate anchors and refine window boundaries
    candidates.sort(reverse=True)
    best_ratio = 0.0
    best_span: tuple[int, int] | None = None
    margin = max(8, qlen // 8)

    checked_centers: list[int] = []
    for _, anchor in candidates:
        if any(abs(anchor - c) < qlen // 2 for c in checked_centers):
            continue
        checked_centers.append(anchor)
        if len(checked_centers) > 8:
            break

        s_lo = max(0, anchor - margin)
        s_hi = min(plen - 1, anchor + margin)
        # First check exact-length windows around anchor
        refine_step = max(1, margin // 6)
        local_best_r = 0.0
        local_best_s = anchor
        local_best_e = min(plen, anchor + qlen)
        for s in range(s_lo, s_hi + 1, refine_step):
            for delta in (-margin // 2, 0, margin // 2):
                e = min(plen, max(s + 1, s + qlen + delta))
                r = difflib.SequenceMatcher(None, norm_quote, norm_page[s:e]).ratio()
                if r > local_best_r:
                    local_best_r = r
                    local_best_s = s
                    local_best_e = e

        # Fine 1-char polish around local best
        for s in range(max(0, local_best_s - refine_step), min(plen, local_best_s + refine_step + 1)):
            for e in range(
                max(s + 1, local_best_e - refine_step),
                min(plen, local_best_e + refine_step + 1),
            ):
                r = difflib.SequenceMatcher(None, norm_quote, norm_page[s:e]).ratio()
                if r > local_best_r:
                    local_best_r = r
                    local_best_s = s
                    local_best_e = e

        if local_best_r > best_ratio:
            best_ratio = local_best_r
            best_span = (local_best_s, local_best_e)

    if best_span is not None and best_ratio >= threshold:
        return (best_ratio, best_span[0], best_span[1])
    return None


def locate(quote: str, doc: Document) -> SourceRef | None:
    """Verify that quote exists in doc via exact, normalized, or fuzzy (>=0.90) match."""
    cleaned = quote.strip()
    if not cleaned:
        return None

    # 1. Exact substring search across pages
    for page in doc.pages:
        pos = page.text.find(cleaned)
        if pos != -1:
            line = _char_offset_to_line(page.text, pos)
            return SourceRef(
                doc_id=doc.doc_id,
                page=page.number,
                line=line,
                quote=cleaned,
                match="exact",
                match_score=1.0,
            )

    # 2. Normalized substring search across pages
    norm_quote = _normalize(cleaned)
    if not norm_quote:
        return None

    page_norms: list[tuple[Page, str, list[int]]] = []
    for page in doc.pages:
        norm_page, idx_map = _normalize_with_map(page.text)
        page_norms.append((page, norm_page, idx_map))
        pos = norm_page.find(norm_quote)
        if pos != -1:
            raw_start = idx_map[pos]
            raw_end = idx_map[min(pos + len(norm_quote) - 1, len(idx_map) - 1)] + 1
            line = _char_offset_to_line(page.text, raw_start)
            matched_snippet = page.text[raw_start:raw_end].strip() or cleaned
            return SourceRef(
                doc_id=doc.doc_id,
                page=page.number,
                line=line,
                quote=matched_snippet,
                match="normalized",
                match_score=0.95,
            )

    # 3. Fuzzy sliding window search (SequenceMatcher ratio >= 0.90)
    best: tuple[float, Page, int, int, list[int]] | None = None
    for page, norm_page, idx_map in page_norms:
        span = _best_fuzzy_span(norm_quote, norm_page, threshold=0.90)
        if span is not None:
            ratio, s, e = span
            if best is None or ratio > best[0]:
                best = (ratio, page, s, e, idx_map)

    if best is not None:
        ratio, page, s, e, idx_map = best
        raw_start = idx_map[min(s, len(idx_map) - 1)]
        raw_end = idx_map[min(max(s, e - 1), len(idx_map) - 1)] + 1
        line = _char_offset_to_line(page.text, raw_start)
        matched_snippet = page.text[raw_start:raw_end].strip() or cleaned
        return SourceRef(
            doc_id=doc.doc_id,
            page=page.number,
            line=line,
            quote=matched_snippet,
            match="fuzzy",
            match_score=round(ratio, 4),
        )

    return None


# --- Number verification ---

_WORD_NUMBERS: dict[str, float] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
    "half": 0.5,
    "quarter": 0.25,
}

# Match numbers like $1,234,567.89, 0.5%, 30, 1.2M, 450k, etc.
_NUM_TOKEN_RE = re.compile(
    r"(?<!\w)(?:\$|USD\s*)?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(%|percent|pct|million|thousand|[kKmMbB])?(?!\w)",
    re.IGNORECASE,
)

# Match hyphenated / spaced compound English numbers like "twenty-four", "one half", "thirty"
_WORD_NUM_RE = re.compile(
    r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[-\s]+(one|two|three|four|five|six|seven|eight|nine))?\b"
    r"|\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|hundred|half|quarter)\b"
    r"(?:\s*(%|percent|pct))?",
    re.IGNORECASE,
)


def _close(a: float, b: float) -> bool:
    if a == b:
        return True
    return math.isclose(a, b, rel_tol=1e-4, abs_tol=1e-6)


def _extract_quote_numbers(quote: str) -> list[tuple[float, bool]]:
    """Extract (numeric_value, is_percent) pairs present in quote."""
    found: list[tuple[float, bool]] = []
    norm_q = quote.translate(_TRANSLATE_MAP)

    for m in _NUM_TOKEN_RE.finditer(norm_q):
        int_part = m.group(1).replace(",", "")
        frac_part = m.group(2)
        unit = (m.group(3) or "").lower()
        num_str = f"{int_part}.{frac_part}" if frac_part is not None else int_part
        try:
            val = float(num_str)
        except ValueError:
            continue

        if unit in {"%", "percent", "pct"}:
            found.append((val, True))
        elif unit in {"k", "thousand"}:
            found.append((val * 1_000.0, False))
            found.append((val, False))
        elif unit in {"m", "million"}:
            found.append((val * 1_000_000.0, False))
            found.append((val, False))
        elif unit == "b":
            found.append((val * 1_000_000_000.0, False))
            found.append((val, False))
        else:
            found.append((val, False))

    # Word numbers (e.g., "thirty (30)", "twenty-four months", "half percent")
    for m in _WORD_NUM_RE.finditer(norm_q):
        is_pct = bool(m.group(4))
        if m.group(1):
            tens = _WORD_NUMBERS[m.group(1).lower()]
            ones = _WORD_NUMBERS[m.group(2).lower()] if m.group(2) else 0
            # Check trailing percent after compound word
            tail = norm_q[m.end() : m.end() + 12].lstrip().lower()
            is_pct = tail.startswith(("%", "percent", "pct"))
            found.append((tens + ones, is_pct))
        elif m.group(3):
            word = m.group(3).lower()
            found.append((_WORD_NUMBERS[word], is_pct))

    # Special fraction phrases: "one-half of one percent", "one-half percent"
    if re.search(r"\b(?:one[-\s]+half|1/2)\s*(?:of\s+one\s+)?(?:%|percent|pct)", norm_q, re.I):
        found.append((0.5, True))
    if re.search(r"\b(?:one[-\s]+quarter|1/4)\s*(?:of\s+one\s+)?(?:%|percent|pct)", norm_q, re.I):
        found.append((0.25, True))

    return found


def number_supported(value: int | float, quote: str) -> bool:
    """Return True if the numeric value appears in the quote.

    Handles comma separators, currency symbols, percentage forms (both 5 and 0.05
    matching '5%'), shorthand suffixes ($1.2M, $450k), and English word numbers
    such as 'thirty (30)' or 'twenty-four'.
    """
    if isinstance(value, bool):
        return True
    try:
        target = float(value)
    except (TypeError, ValueError):
        return False

    if math.isnan(target) or math.isinf(target):
        return False

    candidates = _extract_quote_numbers(quote)
    for num, is_pct in candidates:
        if _close(target, num):
            return True
        if is_pct and _close(target, num / 100.0):
            return True

    return False
