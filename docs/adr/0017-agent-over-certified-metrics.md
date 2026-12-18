# ADR 0017 — An agent that answers with the certified metrics, and is measured

- **Status:** Accepted — signed off by Alejandro Caldentey on 2026-12-18
- **Date:** 2026-12-18
- **Deciders:** Alejandro Caldentey

## Context

The metric catalogue ([ADR 0006](0006-diamond-metrics-layer.md)) defines eight metrics once and generates the SQL, the DAX and the instructions of a Fabric data agent. That agent was never deployed: it needs paid capacity. Layer 3 of the portfolio ("tools: what may the agent touch?") is half built and layer 4 ("measured: how often is it right, and does it say *I don't know*?") is not built at all.

This ADR decides how a language model (Claude, by Anthropic) answers questions about food prices, what it may touch, who pays for each question and how we know how often it is right.

## Options considered

| Option | How the model gets a number | Can it be subtly wrong? | Answers outside the catalogue | Cost to run |
|---|---|---|---|---|
| A. Free SQL | Writes SQL against the tables | Yes: wrong join, wrong aggregation, a query that runs and lies | Yes | Per question |
| B. Tools over the metrics | Picks a metric, countries and years; the code builds the query | Only by picking the wrong metric | No: it must say so | Per question |
| **C. B as the product, A only as a control in the evaluation** | As B; A runs only in CI, on a local copy | As B in public | No in public; measured in CI | Per evaluation run |
| D. Fabric data agent, or DAX through the Execute Queries API | Writes DAX against the semantic model | Yes, as A | Partly | Paid Fabric capacity |

Evidence: in dbt Labs' 2026 benchmark the same model reached 98.2% through a semantic layer and 90.0% writing SQL on the same tables, with the caveat that a semantic layer only answers what has been modelled ([dbt Labs, 2026](https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026)). An independent paired benchmark found the semantic-layer document adds 17 to 23 points across three models ([arXiv 2604.25149](https://arxiv.org/abs/2604.25149)). The first is a vendor measuring its own product; our own evaluation is what makes the decision hold.

## Decision

**Option C.**

- **Read-only tools, no SQL parameter (three at first, four since the first evaluation):**
  - `list_metrics()`: name, unit, meaning, status (certified or experimental) of every published metric.
  - `get_metric(metric, countries, years)`: values at the country-year grain, with the source and the run that published them.
  - `compare_countries(metric, year, top)`: a ranking for one year.

  Few tools with clear names, because every tool is one more choice for the model ([Anthropic, *Writing effective tools for agents*](https://www.anthropic.com/engineering/writing-tools-for-agents)). Inputs are checked against the catalogue: an unknown metric, country or year returns an error the model must report, never a guess.
  - `aggregate(metric, year, countries)`: *added on 2026-12-18 after the first evaluation.* The unweighted mean across countries, only where the catalogue allows one (`rollup` in [`metrics.yaml`](../../metrics/metrics.yaml)); it refuses the others and always says the mean is unweighted. Without it the agent could not answer question C15 and could only refuse.
- **Protocol:** a Model Context Protocol (MCP) server in `agent/`, so any MCP client can use it. The evaluation runner calls the same functions.
- **What it may touch:** the public demo tables `food_price_metric` and `food_price_diamond`, through the public read-only key that the dashboard already uses. Row-level security allows `select` only ([ADR 0008](0008-public-demo-supabase-vercel.md)): no new database user, no schema change, no write path. The tools never fetch a URL the model provides. These controls follow the least-privilege and read-only advice given for agents on databases ([OWASP MCP Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html), [Supabase](https://supabase.com/docs/guides/ai-tools/mcp)).
- **Who pays:** there is no live public chat. The public page shows the answers recorded in the latest evaluation, so a visitor sees exactly what was measured. Anyone can run the MCP server with their own assistant at no cost to the owner. The evaluation uses an Anthropic API key with a spending cap of **10 EUR a month**, stored by the owner as a GitHub secret.
- **How it is measured:** the 27 signed questions, scored 0-2, with correctness and safety scored separately, including questions the agent must refuse. Each question runs 3 times and counts as right only if it is right all 3 times. Option A runs the same questions in CI against a local DuckDB copy, never against the public database. The run is manual and monthly, and the score is published whatever it is. Evaluation design follows [Anthropic, *Demystifying evals for AI agents*](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents).

## Cost per scenario

| Scenario | What it costs | What it buys |
|---|---|---|
| Demo (this repo) | Within the 10 EUR monthly cap per evaluation; 0 EUR between runs | A published score for both options, on the same questions |
| SME | One API bill for internal users; the same read-only tools | Answers that cannot invent a formula |
| Enterprise | Option D or a vendor semantic layer may pay off once a paid Fabric capacity exists | The same evaluation set, to compare it fairly |

## Consequences

- ✅ In public, no SQL is written by a model and nothing can be written to the database.
- ✅ The README's "measured" claim becomes a number, with the control option next to it.
- ✅ No running cost unless an evaluation is run.
- ⚠️ Questions outside the catalogue get "I don't know". That is the intended behaviour, and the evaluation counts it.
- ⚠️ No live demo chat. A reviewer has to read recorded answers or run the server themselves.
- ⚠️ The public read-only key is in the dashboard anyway; the server reads it from an environment variable, never from the repo.

## When we would revisit

- The score for option B is not clearly above option A after two monthly runs → rethink the tools before adding more.
- Repeated real questions fall outside the catalogue → add metrics to the catalogue, not free SQL.
- A paid Fabric capacity exists → add option D to the same evaluation.
