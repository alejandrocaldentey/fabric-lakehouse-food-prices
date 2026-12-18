"""The two ways of answering that ADR 0017 compares, on the same rows.

tools: the three read-only tools of agent/tools.py (the product).
sql:   free SQL on a read-only local copy of the same rows (the control). Never the public database.
"""

from __future__ import annotations

import json
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from agent.server import INSTRUCTIONS
from agent.tools import Source, ToolError, Tools

MAX_TURNS = 8
MAX_TOKENS = 4096  # 1024 left one answer empty: the model spent it all thinking (18 Dec 2026)
MAX_SQL_ROWS = 200
LANGUAGE = " Answer in the language of the question."

TOOL_SPECS = [
    {
        "name": "list_metrics",
        "description": "List the published metrics: name, unit, meaning, status.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_metric",
        "description": "Values of one metric per country (ISO3, e.g. ESP) and year, with alerts.",
        "input_schema": {
            "type": "object",
            "properties": {
                "metric": {"type": "string"},
                "countries": {"type": "array", "items": {"type": "string"}},
                "years": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["metric"],
        },
    },
    {
        "name": "compare_countries",
        "description": "Rank countries by one metric in one year.",
        "input_schema": {
            "type": "object",
            "properties": {
                "metric": {"type": "string"},
                "year": {"type": "integer"},
                "top": {"type": "integer"},
                "highest_first": {"type": "boolean"},
            },
            "required": ["metric", "year"],
        },
    },
]

TOOL_SPECS.append(
    {
        "name": "aggregate",
        "description": "Unweighted mean across countries, only where the catalogue allows one.",
        "input_schema": {
            "type": "object",
            "properties": {
                "metric": {"type": "string"},
                "year": {"type": "integer"},
                "countries": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["metric", "year"],
        },
    }
)

SQL_SPEC = [
    {
        "name": "run_sql",
        "description": "Run one read-only DuckDB SELECT and get up to 200 rows back.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    }
]


@dataclass
class Transcript:
    answer: str
    messages: list = field(default_factory=list)
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


class ToolsArm:
    name = "tools"

    def __init__(self, source: Source):
        self.tools = Tools(source)
        self.system = INSTRUCTIONS + LANGUAGE
        self.specs = TOOL_SPECS

    def call(self, name: str, args: dict) -> dict:
        try:
            return getattr(self.tools, name)(**args)
        except ToolError as exc:
            return {"error": str(exc)}
        except TypeError as exc:
            return {"error": f"Bad arguments: {exc}"}


class SqlArm:
    name = "sql"

    def __init__(self, source: Source, path: Path | None = None):
        self.path = path or Path(tempfile.mkdtemp()) / "control.duckdb"
        metrics = [m["name"] for m in source.metrics()]
        rows: dict[tuple, dict] = {}
        for metric in metrics:
            for r in source.values(metric, None, None):
                key = (r["country_iso3"], r["year"])
                rows.setdefault(key, {"country_iso3": key[0], "year": key[1]})[metric] = r["value"]
        with duckdb.connect(str(self.path)) as con:
            cols = ", ".join(f"{m} DOUBLE" for m in metrics)
            con.execute(f"CREATE TABLE diamond_country_year (country_iso3 TEXT, year INT, {cols})")
            names = ["country_iso3", "year", *metrics]
            con.executemany(
                f"INSERT INTO diamond_country_year VALUES ({', '.join('?' * len(names))})",
                [[r.get(n) for n in names] for r in rows.values()],
            )
            con.execute("CREATE TABLE dim_country (country_iso3 TEXT, country_name TEXT)")
            con.executemany(
                "INSERT INTO dim_country VALUES (?, ?)",
                [[c["country_iso3"], c.get("country_name")] for c in source.countries()],
            )
        self.con = duckdb.connect(str(self.path), read_only=True)
        schema = "; ".join(
            f"{t}({', '.join(c for c, *_ in self.con.execute(f'DESCRIBE {t}').fetchall())})"
            for t in ("diamond_country_year", "dim_country")
        )
        self.system = (
            "Answer questions about food prices in Europe by querying a DuckDB database with "
            f"run_sql. Tables: {schema}. One row per country and year." + LANGUAGE
        )
        self.specs = SQL_SPEC

    def call(self, name: str, args: dict) -> dict:
        query = str(args.get("query", "")).strip()
        if name != "run_sql" or not query.lower().startswith(("select", "with")):
            return {"error": "Only one SELECT (or WITH ... SELECT) is allowed."}
        try:
            cur = self.con.execute(query)
            cols = [d[0] for d in cur.description]
            data = cur.fetchmany(MAX_SQL_ROWS)
        except duckdb.Error as exc:
            return {"error": str(exc).splitlines()[0]}
        return {"columns": cols, "rows": [list(r) for r in data]}


def _dump(block) -> dict:
    return block.model_dump() if hasattr(block, "model_dump") else dict(block)


def ask(client, model: str, arm, question: str) -> Transcript:
    """One question, one arm, until the model stops calling tools (or MAX_TURNS)."""
    t = Transcript(answer="")
    messages: list[dict] = [{"role": "user", "content": question}]
    start = time.monotonic()
    for _ in range(MAX_TURNS):
        resp = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=arm.system,
            tools=arm.specs,
            messages=messages,
        )
        t.input_tokens += resp.usage.input_tokens
        t.output_tokens += resp.usage.output_tokens
        content = [_dump(b) for b in resp.content]
        messages.append({"role": "assistant", "content": content})
        uses = [b for b in content if b["type"] == "tool_use"]
        if resp.stop_reason != "tool_use" or not uses:
            t.answer = "\n".join(b["text"] for b in content if b["type"] == "text").strip()
            if not t.answer:
                t.answer = f"(empty answer: stop_reason={resp.stop_reason})"
            break
        results = []
        for u in uses:
            t.tool_calls += 1
            out = arm.call(u["name"], u.get("input") or {})
            results.append(
                {"type": "tool_result", "tool_use_id": u["id"], "content": json.dumps(out)[:20000]}
            )
        messages.append({"role": "user", "content": results})
    else:
        t.answer = "(no final answer within the turn limit)"
    t.messages, t.seconds = messages, round(time.monotonic() - start, 2)
    return t
