-- gold_price_chain_monthly: the food price chain stage by stage, per country, product and month.
-- Source: Eurostat food price monitoring tool (prc_fpmt_m), index 2025 = 100 at every stage:
--   farm (agricultural commodity prices), import, processor (producer prices of the food
--   industry) and consumer (HICP). See docs/adr/0016-monthly-food-price-chain.md.
-- Year-on-year changes compare with the same month a year earlier by period number, so a
-- missing month yields NULL instead of comparing with the wrong month.
-- The gaps say which stage absorbs or passes on a shock: a positive farm-to-consumer gap
-- means consumer prices rose more than the farm prices behind them.
-- Portable SQL (Spark SQL and DuckDB), ADR 0003.
WITH obs AS (
    SELECT
        country_iso3,
        item_code,
        year,
        month,
        year * 12 + month - 1 AS period,
        series_code,
        value
    FROM silver_price_observation
    WHERE month IS NOT NULL
        AND value > 0
        AND series_code IN ('FARM_PI_M', 'IMPORT_PI_M', 'PROCESSOR_PI_M', 'CONSUMER_PI_M')
),

wide AS (
    SELECT
        country_iso3,
        item_code,
        year,
        month,
        period,
        MAX(CASE WHEN series_code = 'FARM_PI_M' THEN value END) AS farm_index,
        MAX(CASE WHEN series_code = 'IMPORT_PI_M' THEN value END) AS import_index,
        MAX(CASE WHEN series_code = 'PROCESSOR_PI_M' THEN value END) AS processor_index,
        MAX(CASE WHEN series_code = 'CONSUMER_PI_M' THEN value END) AS consumer_index
    FROM obs
    GROUP BY country_iso3, item_code, year, month, period
),

changes AS (
    SELECT
        w.country_iso3,
        w.item_code,
        w.year,
        w.month,
        w.farm_index,
        w.import_index,
        w.processor_index,
        w.consumer_index,
        100.0 * (w.farm_index / p.farm_index - 1) AS farm_yoy_pct,
        100.0 * (w.import_index / p.import_index - 1) AS import_yoy_pct,
        100.0 * (w.processor_index / p.processor_index - 1) AS processor_yoy_pct,
        100.0 * (w.consumer_index / p.consumer_index - 1) AS consumer_yoy_pct
    FROM wide AS w
    LEFT JOIN wide AS p
        ON w.country_iso3 = p.country_iso3
        AND w.item_code = p.item_code
        AND p.period = w.period - 12
)

SELECT
    c.country_iso3,
    c.item_code,
    i.item_name,
    c.year,
    c.month,
    c.farm_index,
    c.import_index,
    c.processor_index,
    c.consumer_index,
    c.farm_yoy_pct,
    c.import_yoy_pct,
    c.processor_yoy_pct,
    c.consumer_yoy_pct,
    c.processor_yoy_pct - c.farm_yoy_pct AS farm_to_processor_gap_pp,
    c.consumer_yoy_pct - c.processor_yoy_pct AS processor_to_consumer_gap_pp,
    c.consumer_yoy_pct - c.farm_yoy_pct AS farm_to_consumer_gap_pp
FROM changes AS c
JOIN seed_chain_item AS i
    ON c.item_code = i.item_code
