"""Load the tables of the semantic model into the prod lakehouse, as Delta in OneLake (ADR 0015).

    python -m publish.onelake --environment prod --dry-run   # the plan; no data, no credentials
    python -m publish.onelake --environment prod             # build from live data and write

The semantic model reads its tables with Direct Lake (ADR 0013), so they must exist as Delta
tables in the lakehouse it points at. CI already builds them from the live APIs for the public
demo; this module writes the same tables to OneLake through its ADLS-compatible endpoint:

- which tables: the ones semantic/model.yaml lists, nothing else, so the lakehouse holds exactly
  what the model can read;
- where: the workspace of the environment (infra/environments.yaml) and the lakehouse and schema
  of the model spec, addressed by name, so no id is stored;
- how: overwrite each table in one Delta commit. Readers keep the previous version until the
  commit lands, and Direct Lake picks up the new version on its next framing;
- who: the same Entra workload identity as the deployment (OIDC, no secret). It is Contributor on
  the prod workspace only.

A table that comes out empty is never written: a failed or partial API call must not wipe prod.
After the load, semantic.check refreshes the model and compares it with the same build.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from infra import deploy as infra_deploy

ROOT = Path(__file__).resolve().parent.parent
MODEL_SPEC = ROOT / "semantic" / "model.yaml"
ONELAKE_HOST = "onelake.dfs.fabric.microsoft.com"
STORAGE_SCOPE = "https://storage.azure.com/.default"

# DuckDB types the model maps to TMDL without loss (semantic.build._TYPES). Anything else must
# be cast in the SQL first, so the Delta schema and the model never disagree.
_WRITABLE = {"VARCHAR", "INTEGER", "BIGINT", "SMALLINT", "DOUBLE", "FLOAT", "BOOLEAN", "DATE"}


class LoadError(RuntimeError):
    pass


@dataclass(frozen=True)
class Target:
    table: str
    uri: str


@dataclass(frozen=True)
class Plan:
    environment: str
    workspace: str
    lakehouse: str
    schema: str
    targets: list[Target]

    def summary(self) -> str:
        lines = [
            (
                f"environment: {self.environment} -> workspace '{self.workspace}', "
                f"lakehouse '{self.lakehouse}', schema '{self.schema}'"
            ),
            *[f"  overwrite {t.table}: {t.uri}" for t in self.targets],
        ]
        return "\n".join(lines)


def table_uri(workspace: str, lakehouse: str, schema: str, table: str) -> str:
    return f"abfss://{workspace}@{ONELAKE_HOST}/{lakehouse}.Lakehouse/Tables/{schema}/{table}"


def plan(environment: str, spec_path: Path = MODEL_SPEC, config: dict | None = None) -> Plan:
    config = config or infra_deploy.load_config()
    envs = config["environments"]
    if environment not in envs:
        raise SystemExit(f"unknown environment {environment!r}; known: {', '.join(envs)}")
    spec = yaml.safe_load(spec_path.read_text())
    src = spec["source"]
    workspace = envs[environment]["workspace"]
    tables = list(spec["tables"])
    return Plan(
        environment=environment,
        workspace=workspace,
        lakehouse=src["lakehouse"],
        schema=src["schema"],
        targets=[
            Target(t, table_uri(workspace, src["lakehouse"], src["schema"], t)) for t in tables
        ],
    )


def check_types(con, table: str) -> None:
    bad = [
        f"{name} {duck_type}"
        for name, duck_type, *_ in con.execute(f"DESCRIBE {table}").fetchall()
        if duck_type not in _WRITABLE
    ]
    if bad:
        raise LoadError(f"{table}: cast these columns in the SQL before loading: {', '.join(bad)}")


def _arrow(con, table: str):
    """Arrow table of a DuckDB table; the method was renamed in DuckDB 2.0."""
    rel = con.sql(f"SELECT * FROM {table}")
    to_table = getattr(rel, "to_arrow_table", None) or rel.arrow
    return to_table()


def write(
    con,
    p: Plan,
    storage_options: dict[str, str] | None = None,
    uri_for: Callable[[Target], str] = lambda t: t.uri,
) -> dict[str, int]:
    """Overwrite each target table. Checks every table before writing any, so a bad table
    leaves the lakehouse untouched. Returns rows written per table."""
    from deltalake import write_deltalake

    counts = {}
    for t in p.targets:
        check_types(con, t.table)
        counts[t.table] = con.execute(f"SELECT COUNT(*) FROM {t.table}").fetchall()[0][0]
    empty = [table for table, n in counts.items() if n == 0]
    if empty:
        raise LoadError(f"refusing to overwrite prod with empty tables: {', '.join(empty)}")

    for t in p.targets:
        data = _arrow(con, t.table)
        write_deltalake(
            uri_for(t),
            data,
            mode="overwrite",
            schema_mode="overwrite",
            storage_options=storage_options,
        )
    return counts


def onelake_storage_options() -> dict[str, str]:  # pragma: no cover - needs Entra ID
    from azure.identity import AzureCliCredential

    token = AzureCliCredential().get_token(STORAGE_SCOPE).token
    return {"bearer_token": token, "use_fabric_endpoint": "true"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--environment", required=True)
    parser.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    parser.add_argument(
        "--no-check", action="store_true", help="skip the semantic model check after the load"
    )
    args = parser.parse_args(argv)

    p = plan(args.environment)
    print(p.summary())
    if args.dry_run:
        return 0

    from transform import pipeline  # pragma: no cover - calls the live APIs

    con = pipeline.run()  # pragma: no cover
    counts = write(con, p, onelake_storage_options())  # pragma: no cover
    for table, n in counts.items():  # pragma: no cover
        print(f"{table}: {n} rows")
    if args.no_check:  # pragma: no cover
        return 0
    # Same build, same run: refresh the model and compare it with what was just written.
    from semantic import check  # pragma: no cover

    return check.verify(con, p.workspace)  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main())
