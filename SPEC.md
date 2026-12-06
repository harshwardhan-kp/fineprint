# Fine Print: technical spec (the contract both builders follow)

Read PRODUCT.md first. Python 3.12, venv already exists at `.venv` (deps installed: mcp[cli], openai, pydantic v2,
pypdf, reportlab, pytest). Do NOT recreate the venv. `.env` holds OPENAI_API_KEY and FINEPRINT_MODEL; load it
with a tiny stdlib loader (no python-dotenv). Never print or commit the key. `.env` is gitignored.

## Layout and ownership
```
fineprint/            # BUILDER A owns
  __init__.py
  __main__.py         # CLI: python -m fineprint review <pkg_dir> [--out out/] [--offline]
  schema.py           # pydantic models below: the single shared format
  docs.py             # load PDF/TXT/MD -> pages/lines; locate(quote) ; number_supported()
  llm.py              # OpenAI client + JSON-schema structured output + response cache
  extract.py          # extract_terms
  lead_time.py        # forecast_lead_time
  exposure.py         # price_exposure
  level.py            # level_commercial (+ clarification drafts)
  pipeline.py         # review_package
  report.py           # HTML report (single self-contained file)
  server.py           # FastMCP stdio server exposing the 5 tools + describe_suite
tests/                # BUILDER A owns
cache/llm_cache.jsonl # written by llm.py, committed
data/                 # BUILDER B owns
  switchgear_480v/    # dev package: 4 quotes as PDF + context.json
  chillers_hq/        # held-out package: 3 quotes as PDF + context.json
  lead_time_history.csv
  SOURCES.md          # how the data was made; all synthetic, fictional vendors
eval/                 # BUILDER B owns
  gold_switchgear_480v.json, gold_chillers_hq.json
  run_eval.py         # scores out/<pkg>/review.json against gold -> docs/EVAL.md
scripts/make_data.py  # BUILDER B owns: generates the PDFs (reportlab)
```
Builders must not edit each other's files. If you need something from the other side, write a stub.

## Package folder format (input)
`<pkg>/context.json`:
```json
{
  "package_id": "SWGR-480V", "project": "Project Alpha (synthetic data center)",
  "equipment_class": "switchgear",              // switchgear|chiller|generator|transformer|ups
  "currency": "USD",
  "quote_date": "2026-11-20",
  "expected_award_date": "2026-12-20", "award_date_latest": "2027-01-31",
  "need_on_site_date": "2027-11-15",
  "energization_date": "2028-02-01",
  "delay_cost_per_week": 85000,
  "assumptions": {                               // every one is shown in the report as an assumption
    "commodity_share": {"copper": 0.22, "steel": 0.12},
    "commodity_annual_vol": {"copper": 0.24, "steel": 0.18},
    "commodity_annual_drift": {"copper": 0.04, "steel": 0.02},
    "requote_uplift_pct": [0.02, 0.06],
    "freight_pct_if_excluded": [0.015, 0.035],
    "cost_of_capital_annual": 0.09,
    "warranty_value_pct_per_year": 0.015,
    "cancel_probability": 0.03,
    "tariff_change_probability": 0.25, "tariff_change_pct": [0.05, 0.15], "imported_share": 0.4,
    "site_not_ready_probability": 0.3, "site_not_ready_months": [1, 4],
    "change_order_hours_expected": [120, 400]
  }
}
```
Quotes: any `*.pdf|*.txt|*.md` in the folder except context.json. `doc_id` = file name. Base price is extracted
by `extract_terms` as clause type `base_price` (see below) with a verified quote.

## Clause taxonomy (12 + base_price). `critical` marks terms whose silence/ambiguity forces needs_human.
| type | params (all optional, typed) | critical |
|---|---|---|
| base_price | total: float, currency: str | yes |
| price_validity | days: int, or expiry_date: date | yes |
| escalation | index: str, share_pct: float (of price it applies to), cap_pct: float or null (null = uncapped), until: "shipment"|"delivery"|"order"|other str, trigger_pct: float | yes |
| tariff_passthrough | applies: bool, note | no |
| payment_terms | deposit_pct: float, milestones: list[str], net_days: int | no |
| liquidated_damages | rate_per_week_pct: float, cap_pct: float, excluded: bool | yes |
| warranty | months: int, starts: "shipment"|"delivery"|"energization"|"substantial_completion"|other, alt_months_from_shipment: int | no |
| delivery_terms | incoterm_or_fob: str, freight_included: bool | no |
| storage | free_days: int, fee_per_month: float or fee_pct_per_month: float | no |
| cancellation | fee_pct: float (or schedule note) | no |
| change_order_rates | labor_rate_per_hour: float, markup_pct: float | no |
| lead_time | weeks_min: int, weeks_max: int, basis: "ARO"|"after_approved_drawings"|other | yes |
| startup_commissioning | included: bool, rate_per_day: float | no |

## Shared models (schema.py), pydantic v2, exact field names
```python
class SourceRef(BaseModel):
    doc_id: str; page: int; line: int | None; quote: str
    match: Literal["exact","normalized","fuzzy"]; match_score: float  # 0..1
class Clause(BaseModel):
    clause_id: str            # f"{bid_id}:{type}"
    bid_id: str; type: str
    status: Literal["present","silent","ambiguous"]
    params: dict              # typed per taxonomy; only values that were verified
    sources: list[SourceRef]  # empty only when silent
    confidence: float         # 0..1, computed in code (see below)
    needs_human: bool; critical: bool
    note: str = ""            # short plain-English summary of the term
    dropped_claims: list[str] = []   # model claims removed because quote/number not found
class BidTerms(BaseModel):
    bid_id: str; vendor: str | None; doc_id: str; clauses: list[Clause]
    model: str; cost_usd: float; latency_s: float; cached: bool
class LeadTimeForecast(BaseModel):
    equipment_class: str; quoted_weeks: list[int] | None
    p10_weeks: float; p50_weeks: float; p90_weeks: float
    ship_date_p10: date; ship_date_p50: date; ship_date_p90: date
    method: str; coverage_heldout: float | None; n_history: int; drivers: list[str]; sources: list[str]
class Input(BaseModel):
    name: str; value: Any; origin: Literal["document","assumption","forecast"]; source: SourceRef | None = None
class ClauseExposure(BaseModel):
    clause_id: str; type: str; usd_p10: float; usd_p50: float; usd_p90: float
    formula: str; inputs: list[Input]; unpriced: bool = False; note: str = ""
class BidExposure(BaseModel):
    bid_id: str; base_price: float | None; items: list[ClauseExposure]
    total_p10: float; total_p50: float; total_p90: float          # exposure only
    adjusted_p10: float; adjusted_p50: float; adjusted_p90: float # base + exposure
    lead_time: LeadTimeForecast | None; unpriced_risks: list[str]
class Clarification(BaseModel):
    bid_id: str; clause_type: str; question: str; why: str; source: SourceRef | None
class Ranking(BaseModel):
    bid_id: str; rank: int; base_price: float | None; adjusted_p10: float; adjusted_p50: float; adjusted_p90: float
class LevelResult(BaseModel):
    package_id: str; ranking: list[Ranking]
    recommendation: Literal["award","hold"]; recommended_bid: str | None
    reasons: list[str]; paper_lowest_bid: str | None; flipped: bool  # paper-lowest != risk-adjusted lowest
    clarifications: list[Clarification]; needs_human: list[str]
class PackageReview(BaseModel):
    package_id: str; context: dict; bids: list[BidTerms]; exposures: list[BidExposure]
    level: LevelResult; run: dict   # model, total cost_usd, latency_s, timestamps
```
Every tool returns `model_dump(mode="json")` of these.

## docs.py
- PDF via pypdf, per page `extract_text()`; split into lines; pages 1-indexed.
- `locate(quote, doc) -> SourceRef | None`: exact substring; else normalized (lowercase, collapse whitespace,
  unify quotes/dashes, drop hyphenated line-breaks, ignore line breaks); else fuzzy (difflib SequenceMatcher over
  a sliding window, accept if ratio >= 0.90). Return page + best line.
- `number_supported(value, quote) -> bool`: the number (allowing 1,000 separators, %, $, "thirty (30)") appears
  in the quote.

## extract.py: extract_terms(doc_path, bid_id=None) -> BidTerms
- One LLM call per doc with strict JSON schema (OpenAI `response_format={"type":"json_schema",...}`): for each of
  the 13 types, status present/silent/ambiguous, params, and `quotes: [verbatim strings]`, plus vendor name.
  Prompt: construction procurement expert; copy quotes verbatim, character for character; terms are often
  in footnotes, general conditions, or exclusions lists; "silent" means the document does not address it;
  "ambiguous" when it addresses it but contradicts itself or is unclear.
- Verify: each quote → locate(). Unlocated quotes are dropped (recorded in dropped_claims). If a present clause
  has no located quote, it becomes "ambiguous" with needs_human. Each numeric param must be number_supported by one
  of its located quotes, else removed + dropped_claims entry.
- Confidence (code): present → 0.95 exact / 0.85 normalized / 0.75 fuzzy, minus 0.15 if any param dropped;
  ambiguous → 0.5; silent → 0.8 (model said silent and no keyword hit) or 0.55 if a keyword scan of the doc
  (e.g. "liquidated", "escalat", "validity", "warrant", "FOB", "storage") finds a hit — then needs_human.
  needs_human = confidence < 0.70 or (critical and status != "present").
- Long docs: if text > ~60k chars, chunk by pages and merge.

## llm.py
- OpenAI SDK, model from FINEPRINT_MODEL (default gpt-5.4-mini). Track usage tokens → cost (put a price table
  constant with a comment saying it's an estimate; configurable).
- Cache: key = sha256(model + prompt + doc text). Stored in cache/llm_cache.jsonl. `--offline` or no key → use
  cache only; on a cache miss without a key, raise a clear error.

## lead_time.py: forecast_lead_time(equipment_class, quoted_weeks=None, award_date=None, history_csv=...)
- History CSV columns: `order_id,equipment_class,vendor_tier,quoted_weeks,actual_weeks,order_date` (synthetic).
- Method: ratio r = actual/quoted per class; split conformal: fit on the older 70% by order_date, calibrate
  quantiles on the newer 30%; forecast = quoted_mid × quantile(r, .1/.5/.9). Report empirical coverage of the
  P10–P90 band on the calibration split as coverage_heldout. If quoted_weeks missing, use the class
  distribution of actual_weeks. Ship dates = award_date + weeks. Drivers: the class median slip, the vendor-tier
  effect if any, and whether the quote basis is "after approved drawings" (add drawing-approval weeks 4–8, stated).

## exposure.py: price_exposure(bid_terms, context, lead_time) -> BidExposure
Seeded Monte Carlo (random.Random(42), N=4000), stdlib only. Per clause:
- escalation: months = quote_date→ship date (sampled from the lead-time P10/P50/P90 as a triangular dist).
  Index change = lognormal(drift, vol·sqrt(t)). Exposure = base × share_pct × max(0, change − trigger),
  capped at cap_pct if present. If share_pct is missing, use the commodity_share assumption (labelled).
  **Uncapped escalation is the big one; it must show.**
- price_validity: P(award after expiry) using a uniform award date between expected and latest → × requote_uplift.
- liquidated_damages: slip_weeks = max(0, ship_p-sample + transit(2w) − need_on_site). Buyer loss = slip ×
  delay_cost_per_week; recovery = min(rate × slip × base, cap × base) (0 if excluded/silent). Exposure = loss − recovery,
  but only the part *attributable to weak terms*: compute vs a reference term of 0.5%/wk capped at 10%; exposure =
  max(0, recovery_ref − recovery_actual). (Explain in the formula string.)
- warranty: months_lost = months between the warranty start event and energization (if starts at shipment) →
  base × warranty_value_pct_per_year × months_lost/12.
- delivery_terms: freight excluded / FOB origin → base × uniform(freight_pct_if_excluded).
- storage: site_not_ready_probability × months × fee (after free_days).
- payment_terms: deposit_pct × base × cost_of_capital × months from award to ship / 12.
- cancellation: cancel_probability × fee_pct × base.
- change_order_rates: hours × (rate − median rate across bids, if >0); with a single bid, 0 plus a note.
- tariff_passthrough (applies): tariff_change_probability × uniform(tariff_change_pct) × imported_share × base.
- startup_commissioning excluded: days(5–10 assumption) × rate, or flagged unpriced if no rate.
- silent critical clauses: `unpriced: true`, added to unpriced_risks, 0 dollars (never invent a number), and
  they push the level step towards HOLD.
Each ClauseExposure lists every Input with origin document (with SourceRef) / assumption / forecast.

## level.py: level_commercial(exposures, bids, context) -> LevelResult
Rank by adjusted_p50. Recommendation "award" when the best bid's adjusted_p90 < the runner-up's adjusted_p50 and
the best bid has no critical needs_human; otherwise "hold", with the exact reasons. flipped = paper-lowest base ≠
risk-adjusted best. Clarifications: one per silent/ambiguous critical clause and per uncapped escalation, written
by template (deterministic, no LLM), citing the source line if there is one. Never sent.

## pipeline.py / __main__.py
`python -m fineprint review data/switchgear_480v [--out out/switchgear_480v] [--offline]` → `review.json`
(PackageReview) + `report.html`. Print a compact terminal summary.

## report.py: report.html, single file, inline CSS, no external assets
Clean, serious, print-friendly (not AI-glossy: no gradients/emoji). Sections: verdict banner (award/hold +
reasons + "paper-lowest vs risk-adjusted"); ranking with horizontal range bars (P10–P90, P50 tick, base-price
marker); a clause matrix (bids × 13 types) with status color + confidence; click a cell to expand: the verbatim
quote, doc + page + match type, params, exposure formula with labelled inputs; lead-time panel; clarification
drafts; assumptions table; run info (model, cost, latency). Must look good in a 1440px screen recording.

## server.py: FastMCP (from mcp.server.fastmcp import FastMCP), stdio
Tools: extract_terms(doc_path), forecast_lead_time(equipment_class, quoted_weeks_min, quoted_weeks_max,
award_date), price_exposure(bid_terms_json, context_json, lead_time_json), level_commercial(exposures_json,
bids_json, context_json), review_package(package_dir), describe_suite(). Paths are restricted to the repo's
data/ and out/ folders. Also `scripts/mcp_demo_client.py` that lists the tools and calls review_package over
stdio.

## tests/ (pytest, offline, no network)
locate() cases (exact/normalized/fuzzy/miss), number_supported, exposure determinism and the uncapped >
capped escalation ordering, level award/hold logic, schema round-trip.
