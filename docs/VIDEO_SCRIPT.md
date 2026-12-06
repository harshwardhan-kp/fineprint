# Fine Print · demo video recording script

Target length 4:30 (hard limit 5:00). One take per scene is fine; cut scenes together afterwards.
Every number below is from the committed run, which is exactly what the hosted reports show.

---

## 0 · Setup (10 minutes, before you hit record)

**Screen:** set your display to 1440×900 or 1512×982 (System Settings → Displays). Hide the Dock, close
notifications (Focus → Do Not Disturb), use a clean browser window with no extra tabs or bookmarks bar.

**Terminal (one window, large font, Cmd + a few times):**

```bash
cd ~/Desktop && git clone https://github.com/harshwardhan-kp/fineprint.git fineprint-demo && cd fineprint-demo
```

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -q -e ".[dev]"
```

```bash
echo "OPENAI_API_KEY=$OPENAI_API_KEY" > .env && clear
```

Do one dry run so nothing downloads on camera:

```bash
python -m fineprint review data/switchgear_480v --out out/dry --offline && clear
```

**Browser: open these 4 tabs, in this order:**
1. https://harshwardhan-kp.github.io/fineprint/ (landing page)
2. https://harshwardhan-kp.github.io/fineprint/demo/switchgear.html (the report you'll walk through)
3. `data/switchgear_480v/vendor_c_ironclad_power.pdf` from the demo folder, opened at **page 3**
   (`open data/switchgear_480v/vendor_c_ironclad_power.pdf`)
4. https://github.com/harshwardhan-kp/fineprint/blob/main/docs/EVAL.md
5. https://harshwardhan-kp.github.io/fineprint/demo/chillers.html (scroll to "Commercial terms")

**Recorder:** Cmd+Shift+5 → "Record Entire Screen" → Options → Microphone: your mic. Or QuickTime → New Screen
Recording. Speak slowly; pause one beat between scenes (easy cut points).

---

## Scene 1 · The hook (0:00 – 0:25)

**On screen:** Tab 1, landing page, top. Don't scroll yet.

**Say:**
> "When a data center buys a switchgear package, the procurement team picks the lowest bid. But the price on the
> cover sheet isn't the real price. The real cost hides in the fine print: price increases tied to copper,
> quotes that expire in 30 days, late-delivery penalties the supplier quietly excludes on page 4.
> We built Fine Print to read that fine print."

**Do:** slowly hover over the three red callouts on the drawing (late-delivery penalties, price expires in 30
days, copper and steel).

---

## Scene 2 · What it is (0:25 – 0:50)

**On screen:** scroll to "three steps, in plain terms".

**Say:**
> "Fine Print is a set of AI specialists, designed as sub-agents for Amber, Kaya's procurement agent.
> It reads every supplier quote, puts a dollar figure on every term in the fine print, and recommends the bid
> that really costs least. Every number shows the exact sentence and page it came from, and when it isn't
> sure, it asks a person instead of guessing."

---

## Scene 3 · Run it (0:50 – 1:15)

**On screen:** switch to the Terminal.

**Type and run:**

```bash
python -m fineprint review data/switchgear_480v --out out/live
```

**Say while it runs (about 25 seconds):**
> "This is a synthetic Project Alpha package: four quotes for 480-volt switchgear from four fictional
> suppliers. Seven specialists run as a chain: they read the terms and the scope of each quote, forecast the
> real lead time, price every term, and level the bids. All four quotes are read in parallel."

**When it finishes, say:**
> "Twenty-five seconds, about eighteen cents. And it flipped the ranking."

(If the live run is slow or errors, run the same command with `--offline` at the end; it replays the recorded
model answers instantly. Say: "this replays the recorded run.")

---

## Scene 4 · The verdict (1:15 – 2:05)

**On screen:** Tab 2, the switchgear report, top.

**Say, pointing at the two boxes under the headline:**
> "Ironclad is the cheapest quote: one million six hundred forty-two thousand dollars, thirty-eight thousand
> below Kestrel. But once the fine print is priced, Ironclad's most likely true cost is two point zero six
> million. It ranks last."

**Point at the ranking chart ("Ranking by true cost"):**
> "The square is the quoted price. The bar is the true cost, from a good case to a bad case, and the red mark is
> the most likely cost. Ironclad's bar is long because its fine print is risky: about four hundred and twenty
> thousand dollars of likely extra cost."

**Point at the verdict:**
> "So the recommendation is: award Kestrel. Even Kestrel's bad case, one point seven three million, is below the
> runner-up's most likely cost. That's why it says award, not hold."

---

## Scene 5 · Show the receipts (2:05 – 3:10)

**On screen:** scroll to "Commercial terms". Click the cell **Ironclad × Price Escalation**.

**Say:**
> "Every cell opens its evidence. Here's Ironclad's escalation clause: price increases tied to copper and steel,
> on forty-five percent of the price, with no cap, until shipment. That's the exact sentence, page 3, matched
> word for word in the PDF."

**Do:** switch to Tab 3 (the PDF, page 3) for two seconds and point at section 3.3, then back to Tab 2.

**Say:**
> "The dollar math isn't done by the AI. It's plain code: here's the formula, and every input is labelled:
> from the document, a forecast, or an assumption you can change."

**Click Ironclad × Liquidated Damages:**
> "Late-delivery penalties: excluded, page 4. That's about a hundred and twenty-two thousand dollars of delay
> risk the buyer would carry."

**Click Meridian × Price Escalation:**
> "Meridian is a tricky one: a five percent cap on page 2, then a footnote on page 3 that overrides it. Fine Print
> cites both pages and prices it as uncapped, the cautious reading, so the risk isn't hidden."

**Switch to Tab 5 (chillers report), click Alpenglow × Warranty (marked Ambiguous · Needs review):**
> "And when a quote truly contradicts itself, like Alpenglow promising eighteen months of warranty on page 2,
> then cutting it in an addendum on page 3, Fine Print doesn't pick one. It marks it ambiguous, confidence
> fifty percent, and sends it to a person. This is the held-out package we never tuned on."

**Switch back to Tab 2.**

**Click Solstice × Liquidated Damages (marked Silent):**
> "And Solstice says nothing at all about late-delivery penalties. Silence is a finding: Fine Print doesn't
> invent a number. It flags it and drafts the question to send."

**Do:** scroll down briefly to "Clarification drafts" so the drafted emails are visible.

---

## Scene 6 · Scope leveling (3:10 – 3:35)

**On screen:** scroll up to "Scope leveling".

**Say:**
> "Bids also cover different things. Scope leveling lines all four up on one common scope: twenty-one
> categories. Ironclad excludes startup and commissioning and leaves freight to the buyer, while the others
> include them; those are already priced in its terms, so they're not counted twice. Ironclad also excludes
> seismic anchor kits, which Meridian includes. A gap is priced only when another bid itemizes it. None did here,
> so instead of guessing, Fine Print drafts the question."

**Do:** click Ironclad's **Seismic Anchorage** cell to show its quote.

---

## Scene 7 · Specialists feed each other (3:35 – 3:55)

**On screen:** scroll to "Lead-time forecast".

**Say:**
> "Ironclad quoted forty-four to fifty weeks. Based on past orders, Fine Print forecasts fifty-one to seventy
> weeks, and that range held for eighty-eight percent of held-out orders. That ship date decides how long the
> copper clause runs and how late the gear lands, so it feeds straight into the dollars."

---

## Scene 8 · Plug it into any agent (3:55 – 4:15)

**On screen:** Tab 1, landing page → click "[for developers]" in the nav, scroll to "designed for Amber, open to
any agent host".

**Do:** click the tabs "ask your agent", then "Claude Code", then click **copy**.

**Say:**
> "Fine Print is an MCP server, so Amber, or any agent, can call one specialist on its own or the whole chain.
> One click to copy, one command to connect."

---

## Scene 9 · Proof and close (4:15 – 4:40)

**On screen:** Tab 4, EVAL.md (scroll so the summary table is visible).

**Say:**
> "We tested it against answer keys written by hand, including a held-out chiller package in different formats
> that we never tuned on. It classified every term correctly on that package, every quote it cited was found
> again in the PDF, and it invented zero sources."

**Back to Tab 1, top of the landing page. Say:**
> "Fine Print: the specialist Amber calls before an award. It reads the fine print, prices it, shows its
> sources, and asks a person when it isn't sure. Team Spark, Track 3."

**Stop recording.**

---

## After recording (10 minutes)

1. Trim the start/end and any pauses (QuickTime: Edit → Trim; or iMovie). Check it's under 5:00.
2. Upload to YouTube as **Unlisted** (or Loom), title: "Fine Print · Kaya AI Grand Challenge · Track 03 · Team Spark".
3. Paste the link into the Devpost form and into README.md under "Live demo".

**If something goes wrong on camera:** keep going; you can re-record just that scene. Every scene starts from a
clear screen so cuts are invisible.
