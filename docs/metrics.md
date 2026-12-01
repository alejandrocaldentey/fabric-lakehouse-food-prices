# Metric catalogue

Generated from [`metrics/metrics.yaml`](../metrics/metrics.yaml). Every published number comes from one definition here and is materialised in `diamond_country_year` (grain: country_iso3, year).

| Metric | Label | Unit | Status | Above the grain | Definition | Owner |
|---|---|---|---|---|---|---|
| `producer_price_change_pct` | Farm-gate price change | % | certified | unweighted mean | Year-on-year change of the agricultural output price index (agricultural goods incl. fruit and vegetables).<br>`t.producer_yoy_pct` | Alejandro Caldentey |
| `consumer_food_price_change_pct` | Consumer food price change | % | certified | unweighted mean | Year-on-year change of the HICP for food and non-alcoholic beverages.<br>`t.consumer_food_yoy_pct` | Alejandro Caldentey |
| `food_price_gap_pp` | Consumer vs farm-gate gap | pp | certified | unweighted mean | Consumer food price change minus farm-gate price change. Positive means consumers paid more than the farm-gate change explains.<br>`t.consumer_food_yoy_pct - t.producer_yoy_pct` | Alejandro Caldentey |
| `pass_through_ratio_lag1` | Pass-through ratio (1-year lag) | ratio | experimental | blank | Consumer food price change this year per point of farm-gate change last year. Undefined when last year's farm-gate change was under 1 point, where the ratio explodes.<br>`CASE WHEN ABS(t.producer_yoy_pct_lag1) >= 1 THEN t.consumer_food_yoy_pct / t.producer_yoy_pct_lag1 END` | Alejandro Caldentey |
| `producer_price_index` | Farm-gate price level | index (2020 = 100) | certified | unweighted mean | Agricultural output price index, chain-linked across Eurostat bases and rebased to 2020 = 100. Compare levels with the consumer index directly.<br>`t.producer_index` | Alejandro Caldentey |
| `consumer_food_price_index` | Consumer food price level | index (2020 = 100) | certified | unweighted mean | HICP food and non-alcoholic beverages, rebased to 2020 = 100.<br>`t.consumer_food_index` | Alejandro Caldentey |
| `headline_inflation_pct` | Headline inflation | % | certified | unweighted mean | Consumer price inflation, all items (World Bank).<br>`c.cpi_inflation` | Alejandro Caldentey |
| `food_inflation_premium_pp` | Food inflation premium | pp | certified | unweighted mean | Consumer food price change minus headline inflation. Positive means food rose faster than the overall basket.<br>`t.consumer_food_yoy_pct - c.cpi_inflation` | Alejandro Caldentey |

## Alert thresholds

Set in [`decisions/rules.yaml`](../decisions/rules.yaml) and applied at the grain (one country and year). The same numbers write the published alerts and the severity measures of the [semantic model](semantic-model.md) ([ADR 0014](adr/0014-alert-thresholds-on-catalogue-metrics.md)).

| Metric | Alert | High | Medium |
|---|---|---|---|
| `producer_price_change_pct` | `farm_gate_shock` Farm-gate price shock | `ABS(value) >= 20` | `ABS(value) >= 10` |
| `food_price_gap_pp` | `margin_squeeze` Downstream margin squeeze | `value <= -10` | `value <= -5` |
| `food_price_gap_pp` | `margin_expansion` Shelf prices outrunning farm-gate | `value >= 10` | `value >= 5` |
| `food_inflation_premium_pp` | `food_inflation_premium` Food outpacing the basket | `value >= 6` | `value >= 3` |
