# Devpost submission text (copy into the form)

**Project name:** Fine Print
**Tagline:** The lowest bid on paper is often not the lowest bid. Procurement specialists Amber calls before an award.
**Track / challenge:** Track 03: Vertical Agents (Amber sub-agents)
**Division:** Students
**Team:** Spark

## Inspiration
Every bid-leveling tool, and most Track 03 entries, compare the price on the cover sheet. On a data center
equipment package, the cost that decides the award hides in the commercial terms: a copper escalation clause
that runs until shipment, a 30-day price validity, liquidated damages excluded on page 4, a warranty that starts
at shipment instead of energization, FOB factory with freight excluded. Nobody prices these under deadline,
so the "cheapest" bid often wins and costs more.

## What it does
Fine Print is a suite of MCP specialists designed for Amber, Kaya's procurement agent (and any MCP client), that can be called alone or as a chain:
- `extract_terms` reads a quote PDF and returns 13 typed commercial terms. Each one is present, silent or
  ambiguous, with a verbatim quote, page, line and confidence score.
- `forecast_lead_time` gives P10/P50/P90 lead times and ship dates, calibrated on held-out order history.
- `price_exposure` turns every term into a dollar range (P10/P50/P90), with the formula, and labels each
  input as document, assumption or forecast.
- `level_commercial` ranks bids by risk-adjusted cost, then recommends an award or a HOLD with reasons, plus
  clarification email drafts (never sent).
- `extract_scope` and `level_scope` line the bids up on one common scope (included / excluded / by others /
  not mentioned), flag every gap where a peer bid includes something this bid doesn't, and price a gap only from
  a peer bid that itemizes it, never by guessing. An unpriced gap becomes a clarification question.
- `review_package` runs the whole chain and writes JSON for Amber and an HTML report for the procurement manager.

## How we built it
- **The model reads; the code checks.** For every term, the model (gpt-6.2-sol, strict JSON schema) must copy
  a verbatim quote. Python finds the quote in the PDF (exact, normalized or fuzzy) and drops anything it can't
  find. Every number must appear inside its own quote.
- **All money math is deterministic Python**: a seeded Monte Carlo over the escalation index path, award date,
  lead time and delivery slip.
- **The specialists feed each other**: the lead-time forecast sets the escalation window and the expected
  delay, so a vendor with a long, uncertain lead time carries more escalation and LD risk.
- **Silence is a finding**: a missing LD clause is unpriced (we never invent a number), flagged for a
  person, and turned into a clarification question.

## Proof
On a hand-labelled benchmark of 7 quotes and 91 terms: 100% clause-status accuracy on the held-out package (98.9–100% across six fresh live runs; the held-out package scored 100% every time), 99.4% parameter accuracy, 100% of cited quotes found in the PDFs, 0 invented sources, and the right award in both packages, where the paper-lowest bid ranks last once its terms are priced. Cost is about $0.046 per quote with gpt-6.2-sol (terms + scope), and 25 s wall time for a 4-bid package. Synthetic data, fictional vendors. The held-out chiller package was written separately, in
different wording and layout (an email-style quote, terms in tables and footnotes), before any agent ran on it.

Scope leveling, on 80 hand-labelled scope items: 98.8% recall, 95.2% precision, 87.3% status accuracy, 0 invented
sources, 100% of quotes verified. Price accuracy is lower (46%): when one priced line bundles several items, we
deliberately leave the price unassigned rather than guess a split.

## Challenges
Real quotes bury terms in footnotes and contradict themselves ("capped at 5%" on page 2, "uncapped above 3%"
in a footnote on page 3). We treat a contradiction as `ambiguous` and send it to a person instead of picking
one.

## What's next
More clause types (limitation of liability, indemnity, retainage), private deployment on open-weight models,
and hand-offs to Track 03 bid-leveling and compliance agents through the shared schema.

## Built with
python, mcp, openai (gpt-6.2-sol), pydantic, pypdf, reportlab
