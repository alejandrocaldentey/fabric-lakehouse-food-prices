# ADR 0014 — Alert thresholds: bound to certified catalogue metrics, compiled to SQL and DAX

- **Status:** Accepted — signed off by Alejandro Caldentey on 2026-12-03
- **Date:** 2026-12-01

## Context

[ADR 0012](0012-decision-layer.md) moved alert thresholds out of dashboards into `decisions/rules.yaml`, compiled to SQL. Two gaps remained:

1. **Rules pointed at columns, not at metrics.** A rule tested `a.food_price_gap_pp` as a raw column name. Nothing stopped a threshold from resting on an experimental metric, or from silently breaking when a metric was renamed in the catalogue ([ADR 0006](0006-diamond-metrics-layer.md)).
2. **Only the pipeline knew the thresholds.** The semantic model ([ADR 0013](0013-direct-lake-semantic-model.md)) and the data agent had the metric but not the threshold. A Power BI author or the agent asked "was that a farm-gate shock?" would improvise one — a different answer from the published alert, which is exactly what ADR 0012 set out to prevent.

The question is where a threshold lives and how every consumer gets the same number.

## Options considered

| Option | Who reviews a threshold change | Same answer in pipeline, BI and agent | One metric, several rules | Rules on non-metric inputs (forecast, staleness, drift) |
|---|---|---|---|---|
| Thresholds as attributes of each metric in `metrics.yaml` | The metric owner, in the same diff as the definition | Yes, if both generators read it | Awkward: the gap metric carries a squeeze and an expansion rule with opposite signs | No — they are not metrics, so a second mechanism is needed anyway |
| Thresholds authored in the semantic model (DAX) or in the dashboard | The report author | No: the pipeline alert and the report can disagree; this is what ADR 0012 rejected | Yes | No |
| **Rules stay in `rules.yaml` and name a certified metric (`metric:`); one condition grammar compiled to SQL and DAX** | The rule owner, in a separate diff; the build checks the metric exists and is certified | Yes, generated from one file and guarded by a parity test | Yes | Yes, through `value:` |

## Decision

**Keep thresholds in `decisions/rules.yaml`, bind them to catalogue metrics by name, and compile one condition grammar into SQL, DAX, the data agent instructions and the docs.**

- A rule declares exactly one of `metric:` (a catalogue metric) or `value:` (an expression over inputs that are not metrics). The four market rules now name their metric.
- The build fails if the metric is not in the catalogue or is not `certified`: an alert is a business commitment and may not rest on an experimental definition. Today this blocks thresholds on the pass-through ratio until it is certified.
- Each level is **one comparison** of `{value}` or `ABS({value})` with a number. The grammar is deliberately small so the same text renders as SQL and as DAX without a translator that could drift. A richer condition is a new rule or a new metric, not a cleverer expression.
- The semantic model gets one **severity measure** per metric-bound rule (display folder *Alerts*): `high`, `medium` or blank, defined only for one country and year, because comparing an average of countries with a country-level threshold is meaningless.
- The data agent instructions list the thresholds and tell the agent to answer "is this a shock?" with the severity measure and never to apply a threshold of its own.
- The metric catalogue doc shows the thresholds next to the metrics; the decisions doc links each rule to its metric.
- A **parity test** evaluates the DAX conditions row by row on a local build and requires them to reproduce `decision_alert` exactly.

## Cost per scenario

No new infrastructure and no new line item in [`cost/model.yaml`](../../cost/model.yaml): rules compile at build time; severity measures are evaluated by the capacity already costed.

| Scenario | What it costs | What it saves |
|---|---|---|
| Demo / PoC (F2) | Four extra measures; negligible CU on a few hundred rows | One review of a threshold instead of one per report |
| SME (F8) | Same; a threshold change is a pull request reviewed by the business owner | Ends "why does the report say medium when the alert said high?" tickets |
| Enterprise (F64) | Governance overhead: a named owner per rule and a review cadence. Severity measures on large fact tables should read aggregate tables, as Diamond already is | Auditable thresholds across many reports and agents; one place to answer a regulator or an auditor |

## Consequences

- ✅ One threshold, one place, three consumers (pipeline alerts, semantic model, data agent) with a test that they agree.
- ✅ Renaming or de-certifying a metric breaks the build instead of silently breaking an alert.
- ✅ The data agent has an explicit, governed answer for judgement questions ("is this high?"), which is where text-to-SQL agents improvise most.
- ⚠️ The condition grammar cannot express bands, combinations of metrics or percentiles. Those need a new derived metric in the catalogue first.
- ⚠️ Rules with a row filter (forecast and staleness alerts, on the latest year only) have no severity measure yet; the build refuses rather than generating a measure that ignores the filter.
- ⚠️ There is still no DAX engine in CI: the parity test checks the condition logic, not DAX syntax. The control queries planned in ADR 0013 after the first deployment cover the rest.

## When we would revisit

- Thresholds need to vary by country, sector or client → move rules to a governed table with an owner per row and keep the YAML as the default.
- More than a handful of judgement questions per metric, or a second BI tool → a dedicated semantic layer that supports metric-level metadata (dbt Semantic Layer, Cube, Fabric IQ ontology), keeping this file as the source it is generated from.
- Business users need to change thresholds without a pull request → an approval workflow writing to the same file, not edits in a report.
