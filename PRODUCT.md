# Fine Print: final product description

Kaya AI Grand Challenge, Edition 2 · Track 03: Vertical Agents (Amber sub-agents)

## One line
Fine Print is a suite of procurement specialists that Amber calls over MCP. It reads the commercial terms in
supplier quotes and turns them into a **risk-adjusted price range per bid**. Every term it reports carries a
verified quote and page.

## The problem
Bid leveling compares the price on the cover sheet. The real cost hides in the terms: a metals escalation
clause, a 30-day price validity, liquidated damages capped at 5%, a warranty that starts at shipment instead of
energization, FOB origin with freight excluded, storage fees if the site isn't ready. On a data center
switchgear package these terms routinely move the true cost by 5–15%, and they're spread across footnotes and
"General Conditions" pages that nobody reads under deadline. The lowest bid on paper is often not the lowest
bid.

## Who uses it, and what they do with it tomorrow
A **procurement manager or estimator** about to recommend an award on a major equipment package (switchgear,
chillers, generators, transformers). They give Fine Print the quotes plus a short project context (need-by
date, expected award date, delay cost per week). They get back:
1. A **commercial-terms matrix**: bids × 12 clause types, each cell marked present / silent / ambiguous, with a
   verbatim quote, the page, and a confidence score.
2. A **dollar exposure range** (P10 / P50 / P90) for every clause, with the formula and each input labelled as
   *from the document (cited)* or *assumption (from your context, change it)*.
3. A **risk-adjusted ranking**: base price + exposure, as ranges. It recommends an award or puts it on
   **hold** when the ranges overlap or a critical term needs a person to look.
4. **Clarification email drafts** (never sent) for every silent or ambiguous critical term, each citing the
   line that triggered it.
5. A one-page **HTML report** a manager can forward, and the same content as JSON for Amber.

## The suite: five specialists, one shared format
Each one is a separate MCP tool. Each can be called alone, and each one's output is the next one's input.

| Specialist | Takes | Returns |
|---|---|---|
| `extract_terms` | one quote document (PDF / TXT / MD) | 12 typed clauses: status, parameters, verified sources, confidence, needs_human |
| `forecast_lead_time` | equipment class + quoted weeks (+ order history CSV) | P10/P50/P90 weeks and ship-date range, with drivers and coverage on held-out history |
| `price_exposure` | clauses + package context (+ lead-time forecast) | $ P10/P50/P90 per clause, with formula and labelled inputs |
| `level_commercial` | several bids' exposures + base prices | risk-adjusted ranking, award or HOLD with reasons, clarification drafts |
| `review_package` | a folder of quotes + context | runs all four in order and writes JSON + an HTML report |

The suite fits together: **the lead-time forecast feeds the escalation exposure**, because escalation runs until
shipment. A vendor with a longer realistic lead time carries more escalation risk, and silent LDs matter more
for an item that's likely to be late.

## Trust rules (enforced in code, not by prompt)
- **The model reads; the code checks.** For every term, the model must copy a verbatim quote. Code finds that
  quote in the document (exact, normalized or fuzzy match), returns the page and line, and **drops** any claim
  it can't find. Every number in a term must appear inside its own quote.
- **All money math is deterministic Python** (seeded Monte Carlo), never the model.
- **Silence is a finding.** A missing LD clause isn't skipped; it's reported as `silent`, priced as unpriced
  risk, and turned into a clarification question.
- **Confidence comes from evidence**: match quality, ambiguity, whether a number was verified. Anything below
  0.70, or any critical term marked ambiguous, gets `needs_human: true`.
- **No built-in answers.** No vendor names or values in the code. The eval runs on a held-out package the
  prompts were never tuned on.
- **Nothing is invented.** All vendors are fictional and labelled synthetic. Every assumption is shown as an
  assumption.

## Proof
- `eval/`: gold labels for 2 packages (dev: 4 switchgear quotes; held-out: 3 chiller quotes written separately,
  in different wording). Reports: clause detection precision/recall, parameter accuracy, silence detection,
  quote verification rate, invented-source count (target 0), and whether the ranking is correct.
- Cost and latency per run, measured and stated in the README.

## Runs how
- `python -m fineprint review data/switchgear_480v`: full chain, writes `out/report.html` + `out/review.json`
- `python -m fineprint.server`: MCP stdio server (Amber / Claude Desktop config in the README)
- Without an API key, replays cached model responses for the included packages. A key is only needed for new
  documents.
- Model: OpenAI `gpt-5.4-mini` (configurable via `FINEPRINT_MODEL`, any OpenAI-compatible endpoint).

## Demo story (5 min)
"Project Alpha, 480 V switchgear, 4 bids. On paper, Vendor C is cheapest by $38k. Fine Print reads the fine
print: C has an uncapped copper escalation clause running until shipment, its realistic lead time is 46–58
weeks, and it excludes LDs on page 4. Risk-adjusted, C is the most expensive bid at P50. Recommendation: award
B, and send C these three clarification questions. Every number traces to a page."
