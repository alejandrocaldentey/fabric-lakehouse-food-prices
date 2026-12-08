"""Normalise raw bronze rows into flat staging records with plain column names.

The shared SQL only ever sees these columns, whatever each API calls them.
The same functions run in the Fabric notebook.
"""

from __future__ import annotations

from ingestion.plan import load_sources

BRONZE_WORLDBANK_COLUMNS = [
    "indicator_id",
    "indicator_name",
    "country_iso3",
    "country_name",
    "year",
    "value",
    "unit",
    "obs_status",
    "ingested_at",
]

BRONZE_EUROSTAT_COLUMNS = [
    "dataset",
    "series_code",
    "item_code",
    "geo_iso2",
    "time",
    "value",
    "unit",
    "ingested_at",
]

# Eurostat uses EU protocol codes for two countries; everything else is ISO 3166-1 alpha-2.
EUROSTAT_GEO_TO_ISO2 = {"EL": "GR", "UK": "GB"}


def eurostat_mappings() -> dict[str, dict]:
    """How each registered Eurostat dataset maps to series and items.

    A dataset either carries one series (``series_code``) or one series per value of a
    dimension (``series_dimension`` + ``series_codes``, e.g. one per stage of the food
    chain). ``item_dimension`` names the dimension that holds the product, if any.
    """
    return {
        s["dataset"]: {
            "series_code": s.get("series_code"),
            "series_dimension": s.get("series_dimension"),
            "series_codes": s.get("series_codes", {}),
            "item_dimension": s.get("item_dimension"),
        }
        for s in load_sources()
        if s["api"] == "eurostat"
    }


def series_by_dataset() -> dict[str, str]:
    """Datasets that carry a single series, for callers that only need that."""
    return {d: m["series_code"] for d, m in eurostat_mappings().items() if m["series_code"]}


def stage_eurostat(row: dict, mappings: dict[str, dict] | None = None) -> dict:
    mappings = mappings or eurostat_mappings()
    m = mappings.get(row.get("_dataset"), {})
    series_dim, item_dim = m.get("series_dimension"), m.get("item_dimension")
    # a stage the registry does not name (or an unregistered dataset) gets no series
    # and is dropped in silver
    series_code = (
        m.get("series_codes", {}).get(row.get(series_dim)) if series_dim else m.get("series_code")
    )
    geo = str(row.get("geo", ""))
    return {
        "dataset": row.get("_dataset"),
        "series_code": series_code,
        "item_code": str(row.get(item_dim)) if item_dim and row.get(item_dim) else "ALL",
        "geo_iso2": EUROSTAT_GEO_TO_ISO2.get(geo, geo),
        "time": str(row.get("time")),
        "value": row.get("value"),
        "unit": row.get("unit", ""),
        "ingested_at": row.get("_ingested_at"),
    }


def stage_worldbank(row: dict) -> dict:
    return {col: row.get(col) for col in BRONZE_WORLDBANK_COLUMNS}
