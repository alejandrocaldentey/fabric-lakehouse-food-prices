# ADR 0016 — The food price chain, stage by stage and month by month

- **Status:** Proposed
- **Date:** 2026-12-08
- **Deciders:** Alejandro Caldentey

## Context

The model answers one question at annual grain: how much of a farm-gate price shock reaches consumer food prices ([ADR 0004](0004-eurostat-instead-of-faostat.md), [ADR 0010](0010-chain-linked-price-indices.md)). It compares two ends of the chain, the agricultural output price index (`apri_pi_outa`) and the HICP for food (`prc_hicp_aind`), for food as a whole. It cannot say **where** in the chain a shock is absorbed or amplified, **for which product**, or **how many months** it takes.

Eurostat's food price monitoring tool (`prc_fpmt_m`) publishes, per country, food product and month, the price index at up to four stages, all on the same base (2025 = 100):

| Stage | Eurostat code | Series in this repo |
|---|---|---|
| Farm (agricultural commodity prices) | `ACPI` | `FARM_PI_M` |
| Import | `IPI` | `IMPORT_PI_M` |
| Processor (producer prices of the food industry) | `PPI` | `PROCESSOR_PI_M` |
| Consumer (HICP) | `HICP` | `CONSUMER_PI_M` |

Measured on 2026-12-08 for the eight products registered here, since January 2000: 155,778 observations, 38 countries in gold. The stages are not published at the same pace: processor, import and consumer run to October 2026, the farm stage only to June 2026. Coverage also differs: 27 countries have a farm and a processor stage, 13 an import stage.

The question is how to bring this into the model without breaking the annual star that the semantic model, the data agent and the public demo already read.

## Options considered

| Option | Grain | Annual model | Effort now | What it answers |
|---|---|---|---|---|
| **A. A separate monthly gold table, product × stage** | country, product, month | Untouched | Small: one source, one SQL file, one contract | Where in the chain and how fast, per product |
| B. Move the whole model to monthly | country, product, month | Rebuilt: facts, Diamond, ML, alerts, semantic model, demo | Large | Same as A, plus one model for everything |
| C. Aggregate the monthly chain to years and add it to `fact_price_annual` | country, year | Extended | Small | Where in the chain, but not how fast: the timing is lost |

## Decision (proposed)

**Option A.** Ingest `prc_fpmt_m` as one more source in [`ingestion/sources.yaml`](../../ingestion/sources.yaml) and build `gold_price_chain_monthly` next to the annual star.

- **Series per stage:** the registry maps the `indx` dimension to one series per stage (`series_dimension`, `series_codes`), and the product (`coicop18`) travels through staging and silver as `item_code`. Single-series sources keep `item_code = 'ALL'`. Annual tables read only rows without a month, so they do not change.
- **Products:** eight, chosen because they have at least a farm, a processor and a consumer stage in most countries: food as a whole (`CP011`), bread, meat, poultry, milk-dairy-eggs, olive oil, potatoes and sugar. The list lives in the registry and in [`transform/seeds/chain_item.csv`](../../transform/seeds/chain_item.csv); a test keeps them equal.
- **No chain-linking:** every stage is on one base (2025 = 100), so ADR 0010 is not needed here. Levels are not comparable with the annual tables (2020 = 100); year-on-year changes are.
- **Year-on-year by period number:** each month is compared with the same month a year earlier by `year * 12 + month`, so a missing month gives NULL instead of a comparison with the wrong month.
- **Gaps between stages:** `farm_to_processor_gap_pp`, `processor_to_consumer_gap_pp` and `farm_to_consumer_gap_pp`, in percentage points of year-on-year change. A positive gap means the later stage rose more (or fell less) than the earlier one.
- **Ragged edge:** the farm stage arrives about four months after the others. The table keeps those months with a NULL farm value; gaps involving the farm stage are NULL until it arrives. Anything that shows "latest" must show the month of each stage, not one date for all.
- **Contract:** [`quality/contracts/gold_price_chain_monthly.yaml`](../../quality/contracts/gold_price_chain_monthly.yaml). Farm year-on-year has no upper bound on purpose: low-base months are real (Belgian potatoes reached +1,495 % in February 2019).
- **Not yet:** the semantic model, `metrics/metrics.yaml`, the public demo and the dashboard do not read the table. Each is a separate step with its own review.

### Open question: a weighted index of our own?

Eurostat already publishes food as a whole (`CP011`) at every stage, weighted its own way. A basket of our own (the eight products weighted with HICP item weights, `prc_hicp_inw`) would let a team track exactly the products it buys, at the price of maintaining weights and explaining why our food index differs from Eurostat's. Proposed default: **use Eurostat's `CP011`** and revisit only if a playbook needs a specific basket.

## Evidence from the first run

- **Olive oil, Spain:** farm prices peaked at +106.8 % year on year (August 2023), consumer prices at +73.5 % two months later (October 2023). On the way down, farm prices fell 58.4 % (March 2025) and consumer prices 45.7 % (June 2025), three months later. In January 2024 the farm stage was +69.9 %, the processor stage +26.3 % and the consumer stage +62.9 %: the processor absorbed part of the rise for a while and then passed it on.
- **Food as a whole, 27 countries, median:** in October 2022 farm prices were +29.9 % and consumer prices +17.8 % (gap −12.2 pp). In June 2026 farm prices were −8.8 % and consumer prices +0.6 % (gap +9.3 pp). Consumer prices follow farm prices up only part of the way and barely follow them down: the asymmetry the playbooks talk about, now measurable per product and stage.

## Cost per scenario

No new line item in [`cost/model.yaml`](../../cost/model.yaml): the table is built in the same CI run.

| Scenario | What it costs | What it buys |
|---|---|---|
| Demo / PoC | About 10 s more to fetch and about 35 s more to build in CI; 73k gold rows (a few MB) | Stage-by-stage pass-through for eight products, live |
| SME | Same pattern up to the full product list (41 products, roughly 5× the rows); the row-by-row bronze load in `run_local` becomes the slow part and should move to Arrow | A team tracks the products it buys |
| Enterprise | Monthly incremental MERGE in the platform ([ADR 0005](0005-load-strategy-window-merge.md)) instead of a full rebuild; their own purchase prices joined at the processor stage | Should-cost and supplier negotiation backed by the chain |

## Consequences

- ✅ The model can say where in the chain a shock is absorbed and how many months it takes, per product.
- ✅ The annual star, the semantic model and the demo are untouched until each step is reviewed.
- ⚠️ Two grains in gold: annual (2020 = 100) and monthly (2025 = 100). Mixing levels across them is wrong; only changes compare.
- ⚠️ Stages arrive at different times; a single "as of" date would mislead.
- ⚠️ Eurostat may rebase the tool (it moved to 2025 = 100 with COICOP 2018). A rebase would need ADR 0010's chain-linking here too.

## When we would revisit

- Eurostat publishes a second base for `prc_fpmt_m` → chain-link as in ADR 0010.
- A playbook or a client needs a specific basket → build the weighted index (open question above).
- The monthly chain becomes a headline of the demo or the data agent → model it in the semantic model and certify its metrics in `metrics/metrics.yaml`.
- The build time in CI matters (more products, more runs) → load bronze through Arrow instead of row by row.
