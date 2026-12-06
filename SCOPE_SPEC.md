# Scope leveling: spec for the 6th and 7th specialists

Read PRODUCT.md, SPEC.md and README.md first. This adds scope leveling to Fine Print without changing anything that
already works: the existing terms extraction, its prompt, its cache entries, exposures, eval and tests must keep
passing unchanged.

## What it answers
"Bids for the same package rarely cover the same things." For every bid: what is included, excluded, by
others (buyer's responsibility), an allowance, optional, or not mentioned. Line the bids up on one common scope,
price the gaps from evidence in the other bids where there is any, and never invent a price.

## Canonical scope categories (generic for equipment packages; the model may also emit "other:<short_name>")
startup_commissioning, field_testing_neta, factory_testing, freight_delivery, offloading_rigging,
installation_anchoring, housekeeping_pads, interconnect_cabling, spare_parts, special_tools,
seismic_anchorage_isolation, sound_attenuation, training, documentation_om, arc_flash_study,
permits_fees, sales_tax, customs_duties, insurance_transit, piping_valves, controls_bms_integration,
water_treatment_fill, refrigerant_charge, temporary_equipment, extended_warranty

## Shared models (add to fineprint/schema.py; do not change existing models)
```python
class ScopeItem(BaseModel):
    category: str                 # canonical key above or "other:<snake_case>"
    label: str                    # short human label as the vendor phrases it
    status: Literal["included","excluded","by_others","allowance","optional","qualified"]
    price: float | None = None    # only if the document states a price for this item (verified number)
    price_basis: str | None = None  # e.g. "itemized lot", "per day", "allowance"
    sources: list[SourceRef]      # at least one verified quote, else the item is dropped
    confidence: float
    note: str = ""
class BidScope(BaseModel):
    bid_id: str; vendor: str | None; doc_id: str; items: list[ScopeItem]
    dropped_claims: list[str] = []; model: str; cost_usd: float; latency_s: float; cached: bool
class ScopeCell(BaseModel):
    bid_id: str
    status: Literal["included","excluded","by_others","allowance","optional","qualified","not_mentioned"]
    item: ScopeItem | None
class ScopeGap(BaseModel):
    bid_id: str; category: str
    status: str                   # excluded | by_others | not_mentioned | optional | allowance | qualified
    priced: bool
    usd_low: float | None; usd_mid: float | None; usd_high: float | None
    basis: str                    # e.g. "median of 3 peer bids that itemize it", "covered by commercial terms (startup_commissioning)", "no peer price: unpriced"
    peer_sources: list[SourceRef] # the peer quotes whose prices were used
    overlaps_term: str | None     # commercial-term clause type that already prices this, if any
class ScopeLevel(BaseModel):
    package_id: str; categories: list[str]
    matrix: dict[str, list[ScopeCell]]   # category -> one cell per bid, bid order = ranking order of input
    gaps: list[ScopeGap]
    per_bid: dict[str, dict]             # bid_id -> {"priced_gap_low","priced_gap_mid","priced_gap_high","unpriced_gaps":[...]} 
    clarifications: list[Clarification] # reuse existing model; one per unpriced excluded/not_mentioned gap that at least one peer INCLUDES
```
PackageReview gets two new optional fields: `scope: ScopeLevel | None = None` and `scope_bids: list[BidScope] = []` (defaults so old review.json still loads).

## Specialist 6: extract_scope(doc_path, bid_id=None, offline=False, model=None) -> BidScope   (fineprint/scope.py)
- ONE separate LLM call per quote with its own system prompt and strict JSON schema (do NOT touch extract.py's
  prompt or schema; the existing cache must keep hitting). Same `<document>` delimiters + untrusted-data rule as
  extract.py rule 9. Prompt: list every scope item the quote explicitly includes, excludes, assigns to the buyer /
  others, prices as an allowance or option; verbatim quotes; map each to a canonical category; one item per
  category per bid (merge duplicates); do not list commercial terms (escalation, validity, payment, LDs, warranty,
  cancellation, storage, change-order rates) as scope.
- Verify exactly like extract.py: every quote through docs.locate(); drop items with no located quote (record in
  dropped_claims); `price` must pass number_supported() against one of the item's quotes, else set to None and log.
- Confidence: 0.95 exact / 0.85 normalized / 0.75 fuzzy match, minus 0.15 if the price was dropped.
- Cached via llm.call_structured like extract.py (separate schema_name "fineprint_scope_extraction").

## Specialist 7: level_scope(bid_scopes, bid_terms, context) -> ScopeLevel   (fineprint/scope.py, deterministic, no LLM)
- categories = union of categories across bids, ordered by how many bids mention them (desc), then name.
- matrix: for each category and bid, the item's status, or "not_mentioned".
- A gap exists for a bid when its cell is excluded / by_others / not_mentioned / optional / qualified while at least one
  OTHER bid has it "included" (or "allowance"). If no bid includes it, it is "common exclusion": not a gap, shown in the matrix only.
- Overlap with commercial terms (avoid double counting): categories startup_commissioning -> clause
  startup_commissioning, freight_delivery / insurance_transit -> delivery_terms, customs_duties -> tariff_passthrough.
  If that clause is present in the same bid's BidTerms, the gap is recorded with overlaps_term set, priced=false,
  basis "covered by commercial terms (<clause>)", and adds $0 here.
- Pricing a non-overlapping gap: peer prices = prices of that category in OTHER bids where status is included and
  price is not None. If >=1 peer price: usd_low=min, usd_mid=median, usd_high=max, priced=true, peer_sources = those
  items' first SourceRef, basis "median of N peer bid(s) that itemize it". Else priced=false, basis "no peer price:
  unpriced" (never invent a number).
- per_bid sums priced gaps (low/mid/high) and lists unpriced gap categories.
- clarifications: deterministic template (no LLM), one per unpriced gap whose status is excluded/not_mentioned and that
  a peer includes, e.g. "Please confirm whether <label/category> is included. <Peer vendor> includes it (<doc> p.N).
  If excluded, please quote it as a separate line item." Cite the bid's own exclusion line when there is one.

## Integration (keep everything else identical)
- pipeline.review_package: after terms extraction, run extract_scope for all quotes in parallel (same pool pattern),
  then level_scope. Add each bid's priced scope gaps to BidExposure as extra ClauseExposure items with
  type "scope_gap", clause_id f"{bid_id}:scope:{category}", usd_p10=low, usd_p50=mid, usd_p90=high, formula
  "median/min/max of peer itemized prices", inputs labelled origin "document" with the peer SourceRef. Recompute that
  bid's total_* and adjusted_* to include them, so level_commercial ranks on terms + scope. Unpriced scope gaps go
  into BidExposure.unpriced_risks as f"scope: {category}". level_commercial behaviour is otherwise unchanged
  (unpriced scope gaps alone do NOT force HOLD; only critical commercial terms do, as today).
- run block: include scope cost/latency in the totals, plus "scope_cost_usd".
- report.py: add a "Scope leveling" section after the commercial-terms matrix, in the CURRENT report design (reuse its
  CSS classes/variables; do not restyle anything else): matrix categories x bids with status chips (included green,
  excluded red, by others/optional/qualified amber, not mentioned grey), price where itemized, click a cell to show the
  verbatim quote + page; under it the gaps table (bid, category, status, priced range or "unpriced", basis, peer
  citation) and the scope clarification drafts. Show "Common exclusions" (excluded by all) as a short line.
- server.py: two new MCP tools extract_scope(doc_path, bid_id=None, offline=False) and level_scope(bid_scopes_json,
  bid_terms_json, context_json); add both to describe_suite; paths restricted as today.
- __main__.py terminal summary: one extra line "Scope: N categories, M gaps (K priced, $X mid), U unpriced".
- tests (offline, no network): level_scope gap logic (peer median pricing, overlap -> $0, common exclusion not a gap,
  not_mentioned vs excluded), schema round-trip incl. PackageReview without scope, and that existing tests still pass.

## Eval (Builder G owns eval/gold_scope_*.json and eval/run_scope_eval.py)
Gold format: {"package_id":..., "bids": {"<file stem>": {"<category>": {"status": ..., "price": number|null,
"page": int}}}} listing every scope item a careful estimator would list from the PDF text, using the canonical
categories above (or other:<name>). Scorer: for each gold (bid, category): found / status correct / price correct
(within 1%); precision = predicted items whose (bid, category) is in gold; quote verification re-checked against the
PDFs with pypdf; invented-source count. Writes docs/SCOPE_EVAL.md. Input: out/<pkg>/review.json (PackageReview.scope
plus the BidScope list; Builder S must store the per-bid BidScope list in review.json as `scope_bids`).
