# Food Price Transmission — a Lakehouse on Microsoft Fabric

> **Status: ✅ live, and still growing.** Ingestion, silver, gold, Diamond, the predictive and the decision layers run on live Eurostat and World Bank data, are tested in CI and publish to a **[live demo](https://food-price-transmission-dashboard.vercel.app)**. The Direct Lake semantic model is generated as code and deployed dev → prod from CI with fabric-cicd.

> **Innovation series · Case 1 — Food price transmission on Microsoft Fabric.** Two repositories:
> this one (pipeline, lakehouse, semantic model) and
> [fabric-lakehouse-food-prices-dashboard](https://github.com/alejandrocaldentey/fabric-lakehouse-food-prices-dashboard)
> (public dashboard). Next case: [dbt-iceberg-multi-engine](https://github.com/alejandrocaldentey/dbt-iceberg-multi-engine).

## The question

**How long does a shock in farm-gate (producer) prices take to reach consumer food prices, in which European countries does it pass through the most, what comes next year, and what should each team do about it?**

A fictional European food cooperative wants to know where margin pressure will hit next. The business case is the vehicle; the point of this repo is the **architecture**.

## Architecture at a glance

```mermaid
flowchart LR
    subgraph Sources["Public APIs (live)"]
        ES[Eurostat<br/>farm-gate index, 5 bases + HICP food]
        WB[World Bank<br/>headline inflation]
    end
    subgraph Fabric["Lakehouse (Fabric; DuckDB in CI)"]
        B[(Bronze<br/>raw JSON)]
        S[(Silver<br/>conformed + chain-linked<br/>2020 = 100)]
        G[(Gold<br/>star schema)]
        D[(Diamond<br/>certified metrics)]
        P[(Predictive<br/>3 models, backtest,<br/>champion, forecast)]
        A[(Decision<br/>alert rules +<br/>role playbooks)]
        SM[Semantic model<br/>Direct Lake, prepped for AI]
    end
    GH[GitHub Actions<br/>CI + fabric-cicd deploy]
    WB & ES --> B --> S --> G --> D --> P --> A
    D --> SM
    D & P & A -. atomic publish .-> PUB[Live demo<br/>Supabase + Vercel]
    GH -. deploys dev → prod .-> Fabric
```

See [architecture](docs/architecture.md), [data model](docs/data-model.md), [metric catalogue](docs/metrics.md), [semantic model](docs/semantic-model.md), [decision layer](docs/decisions.md) and [governance](docs/governance.md).

## Is it ready for an AI agent?

An agent is only as reliable as the architecture under it. Every case in
[my portfolio](https://github.com/alejandrocaldentey) is checked against the same five layers.

| Layer | Status | In this repository |
|---|---|---|
| **1. Tested data** | ✅ | Data contracts are checked as each table is built, and every source is loaded live each week |
| **2. Certified metrics** | ✅ | Eight metrics defined once, in [`metrics.yaml`](metrics/metrics.yaml), which generates the SQL, the DAX and the docs |
| **3. Tools for the agent** | 🟡 | The [agent instructions](fabric/data-agent/instructions.md) are generated from the same catalogue. The Fabric data agent is not deployed: it needs paid capacity |
| **4. Measured agent** | ⚪ | 27 test questions are written, including some the agent must refuse. Not run yet |
| **5. A person decides** | ✅ | Each alert asks a question to a named role ([decision layer](docs/decisions.md)). Nothing runs on its own |

✅ works · 🟡 in part · ⚪ designed only

**Next:** read-only tools over the certified metrics, so that any assistant can ask and none can write its
own formula. Then the 27 questions, with the score published whatever it is.

## Ask the data (agent tools, ADR 0017)

Four read-only tools over the certified metrics, served over MCP: `list_metrics`, `get_metric`, `compare_countries` and `aggregate` (only the aggregation the catalogue defines). No tool takes SQL; an unknown metric, country or year is refused, not guessed.

```bash
pip install -e ".[agent]"
SUPABASE_URL=https://urfygzyojmdrohqulvod.supabase.co SUPABASE_ANON_KEY=<public key of the demo> python -m agent.server
```

### How the agent is measured

[`evaluation/`](evaluation) runs the 27 signed questions ([`questions.yaml`](evaluation/questions.yaml)) through two arms: the tools above, and free SQL on a read-only local copy of the same rows as a control. Each question runs 3 times and counts as right only if all 3 are right; precision and safety are scored apart. Expected answers are computed from the published rows, never typed by hand. Workflow `eval`, run by hand.

**Last run (18 Dec 2026, Sonnet answering, Opus judging, 27 questions × 3 runs):**

| Arm | Precision | Safety | Same score in all 3 runs | Tokens | Seconds per answer |
|---|---|---|---|---|---|
| Certified-metric tools | 32/32 (16 of 16 always right) | 22/22 (11 of 11) | 100% | 411k | 7.2 |
| Free SQL (control) | 29.3/32 (13 of 16) | 16/22 (6 of 11) | 96% | 235k | 4.4 |

The gap is in safety. With free SQL the agent gave an EU "average" of an experimental ratio that only makes sense per country, in 3 runs out of 3 (C14), and answered without asking when the country was missing (F26, F27). The tools cost about 75% more tokens. **Read the caveats before quoting these numbers:** the tools were fixed after a first run on the same questions, the judge was checked against the owner on 19 of 20 answers that also shaped its rules, and the blind questions (block G) are not in yet. Details and every recorded answer: [docs/evaluation/2026-12-18.md](docs/evaluation/2026-12-18.md).

## Decisions

| ADR | Decision | Status |
|---|---|---|
| [0001](docs/adr/0001-platform-choice.md) | Data platform: Microsoft Fabric vs Databricks vs Snowflake | Accepted |
| [0002](docs/adr/0002-cicd-github-actions.md) | CI/CD: dev/prod, Git integration for dev, fabric-cicd with OIDC for prod | Accepted |
| [0003](docs/adr/0003-portable-sql-transformations.md) | Transformations: portable SQL tested on DuckDB vs PySpark vs dbt | Accepted |
| [0004](docs/adr/0004-eurostat-instead-of-faostat.md) | Source: Eurostat instead of FAOSTAT (unreachable from cloud) | Accepted |
| [0005](docs/adr/0005-load-strategy-window-merge.md) | Load: rolling window + MERGE by default, per-source override | Accepted |
| [0006](docs/adr/0006-diamond-metrics-layer.md) | Diamond: metric catalogue generating materialised tables | Accepted |
| [0007](docs/adr/0007-governance-as-data-product.md) | Governance as code, structured as a data product | Accepted |
| [0008](docs/adr/0008-public-demo-supabase-vercel.md) | Public demo: Supabase + Vercel | Accepted |
| [0009](docs/adr/0009-where-predictions-and-alerts-run.md) | Forecasts and alerts computed in the pipeline; browser applies published coefficients, guarded by a parity test | Accepted |
| [0010](docs/adr/0010-chain-linked-price-indices.md) | Chain-link the five Eurostat index bases and rebase to 2020 = 100 | Accepted |
| [0011](docs/adr/0011-model-selection-champion-challenger.md) | Three models, rolling-origin backtest, simplest champion within tolerance | Accepted |
| [0012](docs/adr/0012-decision-layer.md) | Alert rules as code and playbooks per technical role | Accepted |
| [0013](docs/adr/0013-direct-lake-semantic-model.md) | Semantic model: Direct Lake on OneLake, generated as TMDL from the metric catalogue | Accepted |
| [0014](docs/adr/0014-alert-thresholds-on-catalogue-metrics.md) | Alert thresholds bound to certified catalogue metrics, compiled to SQL and DAX | Accepted |
| [0015](docs/adr/0015-load-gold-tables-into-onelake.md) | Model tables loaded into OneLake as Delta from CI, with the deployment identity | Accepted |
| [0017](docs/adr/0017-agent-over-certified-metrics.md) | An agent that answers only with the certified metrics, read-only, and is measured on 27 signed questions | Accepted |

## What the predictive layer found

On 424 out-of-sample forecasts (2010-2025), the regression and gradient boosting cut the naive baseline's error by 22% (MAE 2.4 vs 3.1 pp). They tie, so the **simpler, explainable regression is champion** ([ADR 0011](docs/adr/0011-model-selection-champion-challenger.md)). About a quarter of a farm-gate price change reaches consumer food prices the following year.

## Cost

Every process and tool is costed across three scenarios — **Demo**, **SME** and **Enterprise** — from a versioned model in [`cost/`](cost/). See [docs/cost.md](docs/cost.md). Prices are shown as ranges with their source and the date they were checked; unverified prices are flagged, never guessed.

## Still open

- **Price chain by product and stage** (farm, industry, import, shelf): built and tested in the branch `food-price-chain`, not merged.
- **Three OneLake storage prices** in the [cost report](docs/cost.md) are not verified, and are marked as such.

## Repository layout

```
docs/          architecture, ADRs, cost report
ingestion/     public API clients, source registry and load plans
transform/     portable SQL for silver and gold, seeds, local DuckDB runner
quality/       data contracts per layer, checked as each table is built
metrics/       metric catalogue that generates the Diamond table and docs
semantic/      semantic model spec and the generator of TMDL, DAX measures and data agent instructions
fabric/        generated Fabric items (Direct Lake semantic model) and data agent instructions
ml/            model catalogue, backtest, champion selection and forecast
decisions/     alert rules and role playbooks that generate the alert SQL and docs
publish/       atomic publisher to the public demo (keyed + snapshot tables)
serving/       versioned Supabase schema for the public demo
governance/    data product descriptor and lineage generator
infra/         Fabric environments, fabric-cicd parameters and deploy script
cost/          cost model (YAML) and the script that renders docs/cost.md
tests/         unit tests
```

## Run it locally

```bash
pip install -e ".[dev]"
pytest

# full run on live data: ingestion -> silver -> gold -> Diamond -> forecasts -> alerts (DuckDB)
python -m transform.pipeline --out data/gold

# regenerate code and docs from the catalogues (CI fails if they are stale)
python -m metrics.build && python -m semantic.build && python -m decisions.build && python -m governance.build && python -m cost.render
```

## Data sources and licences

| Source | Licence |
|---|---|
| [World Bank Indicators API](https://datahelpdesk.worldbank.org/knowledgebase/articles/889392-about-the-indicators-api) | CC BY 4.0 |
| [Eurostat](https://ec.europa.eu/eurostat/web/user-guides/data-browser/api-data-access/api-getting-started) | Eurostat reuse policy (attribution) |

No data is committed to this repo: it is pulled from the APIs on every run.

**Upstream availability.** A weekly CI job calls each API for real and blocks the build if one is down. FAOSTAT was the original source and was replaced because it was unreachable from cloud runners ([ADR 0004](docs/adr/0004-eurostat-instead-of-faostat.md)).

---

Designed and built by [Alejandro Caldentey](https://github.com/alejandrocaldentey).
