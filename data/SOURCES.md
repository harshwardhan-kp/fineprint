# Data Sources & Provenance

**All data in `data/` is 100% synthetic.** No real client data, real vendor quotes, real procurement histories, or real manufacturer/product names were used anywhere in this repository.

## How the data was generated

Every file in `data/` is deterministically produced by the seeded Python generator script [make_data.py](file:///home/harsh/agy-mcp/workspace/fineprint/scripts/make_data.py) using `reportlab` (for PDF quotes) and Python's standard library `random` module (for historical lead-time records):

1. **Development package (`data/switchgear_480v/`)**
   - 4 synthetic 480 V switchgear supplier quote PDFs (3–4 pages each) for a fictional project (*Project Alpha (synthetic data center)*) plus `context.json`.
   - All four suppliers and product designations are invented:
     - *Meridian Power Assemblies LLC* (`QX-480 Series`)
     - *Kestrel Electrics Corp.* (`KE-4800 ProLine`)
     - *Ironclad Switchgear Systems Pvt. Ltd.* (`IC-480V-MK4`)
     - *Solstice Grid Technologies Inc.* (`SG-480X`)
2. **Held-out evaluation package (`data/chillers_hq/`)**
   - 3 synthetic water-cooled centrifugal chiller quote PDFs (2–3 pages each) for a fictional headquarters central plant (*Northgate Campus Central Plant (synthetic headquarters)*) plus `context.json`.
   - Written independently with distinct document structures and layouts (a tabular commercial matrix with a footnote-only storage clause, an email-style commercial offer with an attached rider, and a Division 23 specification bid book with a superseding addendum note).
   - All three suppliers and models are invented:
     - *Borealis Thermal Systems Inc.* (`BT-1200W`)
     - *Veridian Industrial Cooling Ltd.* (`VC-950C`)
     - *Alpenglow Mechanical & HVAC Corp.* (`AG-1100W`)
3. **Synthetic lead-time history (`data/lead_time_history.csv`)**
   - 420 synthetic historical purchase orders spanning `2022-01` through `2026-10` across five equipment classes (`switchgear`, `chiller`, `generator`, `transformer`, `ups`) and three vendor tiers (`tier1`, `tier2`, `tier3`), generated with fixed seed `202604`.
   - Actual-to-quoted lead-time ratios are drawn from right-skewed lognormal distributions so that most orders slip modestly while a long right tail captures severe supply-chain delays, with transformers exhibiting the largest delays and slips easing slightly in more recent years.

## Why the wording mimics real supplier quotes

Real US and Indian electrical/mechanical equipment proposals frequently scatter critical commercial risk across multiple pages—burying exclusions in "General Conditions of Sale", placing override language in footnotes or addenda, writing numbers in legal form (e.g., *"thirty (30) days"*), or omitting clauses like liquidated damages altogether. The synthetic PDFs deliberately replicate these structural patterns to test extraction accuracy, quote verification, silence detection, and ambiguity detection without relying on proprietary commercial documents.

## Reproducing the data

```bash
.venv/bin/python scripts/make_data.py
```
