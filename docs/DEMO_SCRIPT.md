# Demo video script (target 4:30, hard limit 5:00)

Record at 1440×900. Two windows: terminal (left) and the browser with `out/switchgear_480v/report.html`.
Numbers in [brackets] are filled in from the final run.

**0:00 – 0:25 · The problem**
"Every bid-leveling tool compares the price on the cover sheet. On a data center switchgear package, the real
cost hides in the terms: escalation clauses, price validity, LD caps, warranty start, freight. They sit in
footnotes and General Conditions pages nobody reads under deadline. Fine Print reads them."

**0:25 – 0:50 · The setup**
Show `data/switchgear_480v/`: 4 quote PDFs + context.json. "Project Alpha, 480 V switchgear, four
fictional vendors, all synthetic data. The context holds our need-by date, award date and delay cost per week,
plus every assumption, labelled as an assumption."

**0:50 – 1:20 · Run it**
`python -m fineprint review data/switchgear_480v`. Show the terminal summary. "Five specialists in a chain:
extract terms, forecast lead time, price the exposure, level the bids, write the report. [N] seconds, [$X]."

**1:20 – 2:30 · The verdict (report.html)**
The banner shows "[Vendor C] is lowest on paper by $[38k]. Risk-adjusted, it's [last]." Point at the range bars:
P10–P90 of risk-adjusted cost, with the base-price marker. "Recommendation: [award B / hold], for these reasons."

**2:30 – 3:30 · Trust: click into a cell**
Click C × escalation. Show the verbatim quote, "page 3, exact match", confidence 0.95, and the formula: base ×
copper share × index move until shipment, uncapped. Point out which inputs come from the document (cited) and
which are assumptions. Click C × LDs: "excluded on page [4]". Click a **silent** cell: "Silence is a finding.
It's unpriced, it's flagged, and it becomes a clarification question." Show an **ambiguous** cell: two clauses
contradict, so it goes to a person instead of the agent guessing.

**3:30 – 4:00 · How the specialists feed each other**
Lead-time panel: "Quoted 38–44 weeks after approved drawings. Our forecast is [P10–P90], with [coverage]%
coverage on held-out order history. That ship date drives the escalation window. Longer realistic lead time
means more escalation risk."

**4:00 – 4:25 · Amber calls it over MCP + proof**
Run `python scripts/mcp_demo_client.py`: lists the tools, calls review_package. Show docs/EVAL.md: held-out
chillers package, written in different wording: [clause accuracy], [0] invented sources, [quote verification %].

**4:25 – 4:40 · Close**
"Fine Print: the specialist Amber calls before an award. It reads the fine print, prices it, cites it, and
asks a person when it isn't sure."
