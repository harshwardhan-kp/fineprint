# Demo video script (target 4:30, hard limit 5:00)

Record at 1440×900 with two windows: a terminal in the repo with the venv active, and a browser.
Before recording, run once so everything is warm:
`python -m fineprint review data/switchgear_480v --out out/switchgear_480v --offline`

**0:00 – 0:25 · The problem** (show slide 2, or the Ironclad PDF open at page 3)
"Every bid-leveling tool compares the price on the cover sheet. On a data center switchgear package, the real
cost hides in the terms: escalation clauses, price validity, liquidated damages, warranty start, freight.
They sit in footnotes and General Conditions pages nobody reads under deadline. Fine Print reads them."

**0:25 – 0:50 · The setup** (show `data/switchgear_480v/` in Finder or `ls`)
"Project Alpha, 480 V switchgear, four quotes from fictional vendors. All of it is synthetic data. The context
file holds our award date, need-on-site date and delay cost per week, plus every assumption, labelled as an
assumption."

**0:50 – 1:20 · Run it**
`python -m fineprint review data/switchgear_480v --out out/switchgear_480v`
(live, about 25 s; or add `--offline` to replay instantly)
"Seven specialists in a chain: read the terms and the scope, forecast lead time, price the exposure, level the
bids, write the report. Four quotes, every call in parallel, 25 seconds, eighteen cents."

**1:20 – 2:20 · The verdict** (`open out/switchgear_480v/report.html`)
"Ironclad is the cheapest on paper, $1.642 million, $38k under Kestrel. Once its terms are priced, it ranks
last: $2.06 million at P50. Its terms add $420k at P50 and $688k at P90." Point at the range bars: the diamond
is the paper price, the bar is the P10–P90 risk-adjusted cost.
"Recommendation: award Kestrel. Its worst case, $1.73 million at P90, is still below the runner-up's median.
That's why it says AWARD and not HOLD."

**2:20 – 3:15 · Trust: click into cells**
- Click **Ironclad × Escalation**: "Three verbatim quotes, page 3, lines 11 to 13, exact match. 45% of the price
  indexed to copper and steel until shipment, no cap. The formula is right here. Inputs from the document are
  marked document, with the page; volatility is marked assumption."
- Click **Ironclad × Liquidated Damages**: "Excluded, page 4. That's $122k of delay risk the buyer carries."
- Click **Meridian × Escalation**: "Ambiguous: page 2 caps escalation at 5%, a footnote on page 3 removes the
  cap. Fine Print doesn't pick one. Confidence 50%, sent to a person."
- Click **Solstice × Liquidated Damages**: "Silent. Silence is a finding: it's not priced, because we never
  invent a number. It's flagged, and it becomes a clarification question." Scroll to the clarification drafts.

**3:15 – 3:35 · Scope leveling** (scroll to "Scope leveling")
"The same bids, lined up on one common scope: 21 categories. Ironclad excludes startup and commissioning and
leaves freight to the buyer, while the others include them; those are already priced in its terms, so they aren't
counted twice. Ironclad also excludes seismic anchor kits, which Meridian includes. A gap is priced only when
another bid itemizes that item. None did here, so instead of guessing, Fine Print drafted the question to send."
Click Ironclad's seismic cell to show its quote.

**3:35 – 4:00 · The specialists feed each other** (lead-time panel)
"Ironclad quoted 44 to 50 weeks after approved drawings. Our forecast is 51 to 70 weeks, P10 to P90, with 88%
coverage on held-out order history. That ship date sets how long escalation runs and how late the gear lands,
so it drives the escalation and LD dollars."

**4:00 – 4:30 · Amber calls it over MCP, and the proof**
`python scripts/mcp_demo_client.py --package data/switchgear_480v --out out/mcp_demo --offline`
"Eight MCP tools; Amber can call any specialist alone or the whole chain."
Open `docs/EVAL.md`: "On a held-out chiller package, written separately in different wording: 100% of terms
classified correctly, every cited quote found again in the PDF, and zero invented sources."

**4:30 – 4:45 · Close**
"Fine Print: the specialist Amber calls before an award. It reads the fine print, prices it, cites it, and asks
a person when it isn't sure."
