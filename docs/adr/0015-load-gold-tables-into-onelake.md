# ADR 0015 — Loading the model tables into OneLake: Delta written from CI

- **Status:** Accepted — signed off by Alejandro Caldentey on 2026-12-03
- **Date:** 2026-12-03
- **Deciders:** Alejandro Caldentey

## Context

The first release to prod (pull request #1) published the lakehouse `lh_food_prices` and the Direct Lake semantic model to `food-prices-prod` ([ADR 0002](0002-cicd-github-actions.md), [ADR 0013](0013-direct-lake-semantic-model.md)). The lakehouse is empty. The pipeline builds silver, gold and Diamond with DuckDB inside CI and publishes them to the public Supabase demo ([ADR 0008](0008-public-demo-supabase-vercel.md)); nothing writes to OneLake. Direct Lake reads Delta tables in the lakehouse, so the model deploys but answers nothing, and the data agent and the control queries of ADR 0013 cannot run.

The question is how the four tables the model reads (`dim_country`, `dim_series`, `fact_price_annual`, `diamond_country_year`) get into OneLake, and who runs the transformation.

## Options considered

| Option | Where the transformation runs | One code path for demo and Fabric | New identity or secret | Fabric capacity used | Effort now |
|---|---|---|---|---|---|
| **A. Write Delta from CI** (delta-rs over the OneLake ADLS endpoint) | GitHub Actions, the same DuckDB build as the demo | Yes | No: the deployment identity, OIDC | Only the OneLake writes | Small |
| B. Fabric notebook or pipeline runs the Python in Fabric | Fabric Spark or Python notebook, scheduled in Fabric | No: a second runtime to keep in step, or the repo code imported into a notebook | Notebook runs as the owner; schedule lives in Fabric | Every run, on a trial that ends ~30-Jan-2027 | Medium |
| C. Shortcut to files written elsewhere (ADLS Gen2 or S3) | CI, writing to an external store | Yes | Yes: a storage account and its access | None for the data | Medium, plus a storage bill |
| D. Mirror the Supabase tables into Fabric | CI (already), Fabric mirrors Postgres | Yes | A database connection with credentials in Fabric | Mirroring compute | Unclear: Supabase is not a native mirroring source; open mirroring needs custom code |

## Decision

**Option A. CI writes the model tables as Delta into the prod lakehouse with [`publish/onelake.py`](../../publish/onelake.py), signed in as the deployment identity.**

- **Which tables:** exactly the tables in [`semantic/model.yaml`](../../semantic/model.yaml). The lakehouse holds what the model reads, nothing else.
- **Where:** `abfss://food-prices-prod@onelake.dfs.fabric.microsoft.com/lh_food_prices.Lakehouse/Tables/dbo/<table>`, addressed by name. The workspace comes from [`infra/environments.yaml`](../../infra/environments.yaml); the lakehouse and schema from the model spec. No id is stored.
- **How:** one Delta overwrite per table. Readers keep the previous version until the commit lands; Direct Lake frames the new version.
- **When:** job `load-onelake` of [`ci.yml`](../../.github/workflows/ci.yml), on `main`, after the live smoke test and after any deployment, and on the weekly schedule, so prod is refreshed with the demo.
- **Safety:** every table is checked before any is written. An empty table (a failed or partial API call) or a column type the model cannot map without loss stops the load and leaves prod as it was.
- **Check:** in the same job and with the same build, [`semantic/check.py`](../../semantic/check.py) refreshes the model, so Direct Lake frames the new versions, and compares it through the Execute Queries REST API: every certified measure for a sample of country-years against `diamond_country_year`, plus the rules above the grain (unweighted means, blank pass-through ratio, blank severities). A mismatch fails the job: green must mean the numbers in Power BI are right.
- **Fixed identity for the model:** Direct Lake reads OneLake through the cloud connection `onelake-lh_food_prices-prod-wsi`, authenticated with the workspace identity of `food-prices-prod`, not with SSO. The Execute Queries API refuses service principals on models with SSO, so without it the check cannot run. The connection is named in [`infra/environments.yaml`](../../infra/environments.yaml); `infra/deploy.py` resolves its id and fabric-cicd binds it after every publish, in strict mode. Added 2026-12-03 after the first check failed with 401.
- **Who:** the same Entra workload identity as `deploy-fabric` (environment `prod`, immutable OIDC subject, no secret), Contributor on the prod workspace only. Dev keeps no data: it is for authoring the model, not for testing numbers.

## Cost per scenario

No new line item in [`cost/model.yaml`](../../cost/model.yaml): the build already runs in CI for the demo, and four small tables add negligible OneLake storage.

| Scenario | What it costs | What it buys |
|---|---|---|
| Demo / PoC (F2) | A few minutes of CI per run; OneLake writes of a few MB | The deployed model answers with real data; the data agent can be tested |
| SME (F8) | Same pattern holds up to a few GB per run; above that CI runners and full overwrites get slow | One pipeline for every consumer, no notebooks to keep in step |
| Enterprise (F64) | Not this option: transformations belong in the platform (option B or Fabric Data Factory), with incremental MERGE instead of full overwrite | — |

## Consequences

- ✅ Prod gets data with no new runtime, secret or schedule outside the repo.
- ✅ The numbers in Power BI, the data agent and the public demo come from the same build of the same run.
- ✅ An API outage cannot wipe prod.
- ⚠️ The transformation runs outside Fabric. A reviewer may expect notebooks or Data Factory; the ADR is the answer, and option B is the path at scale.
- ⚠️ Full overwrite every run: fine for thousands of rows, wrong for large facts. Delta history grows; a `VACUUM` policy is needed if runs become frequent.
- ⚠️ Needs the tenant setting that lets apps outside Fabric access OneLake. It is on by default; if an admin turns it off, the load fails loudly.

## When we would revisit

- Data volume above a few GB per run, or loads more than daily → option B with incremental MERGE ([ADR 0005](0005-load-strategy-window-merge.md)).
- A second consumer inside Fabric (notebooks, other models) needs silver or bronze too → land bronze in OneLake `Files/` and move the transformation into Fabric.
- The Fabric trial ends without a paid capacity → keep the code and the ADR; stop the job by setting `FABRIC_DEPLOY_ENABLED` to `false`.
