"""Deploy the Fabric items in fabric/workspace/ to a workspace with fabric-cicd (ADR 0002).

    python -m infra.deploy --environment prod --dry-run   # offline: what would be deployed
    python -m infra.deploy --environment prod             # deploys; needs `az login` (CI: OIDC)

Dev is not deployed from here: the dev workspace is synced by Fabric Git integration on the
`dev` branch. Prod is deployed from `main` by .github/workflows/deploy-fabric.yml.

The dry run needs neither credentials nor network, so CI checks the plan on every pull request.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ENVIRONMENTS_FILE = ROOT / "infra" / "environments.yaml"
FABRIC_API = "https://api.fabric.microsoft.com/v1"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"


@dataclass
class Plan:
    environment: str
    workspace: str
    repository_directory: Path
    parameter_file: Path
    item_types: list[str]
    items: list[tuple[str, str]]  # (type, display name), in scope
    skipped: list[tuple[str, str]] = field(default_factory=list)  # out of scope
    unpublish_orphans: bool = False
    # semantic model display name -> cloud connection display name (ids resolved at deploy time)
    connections: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        lines = [
            f"environment: {self.environment} -> workspace '{self.workspace}'",
            f"repository directory: {self.repository_directory}",
            f"item types in scope: {', '.join(self.item_types)}",
        ]
        if self.items:
            lines += [f"  publish {t}: {n}" for t, n in self.items]
        else:
            lines.append("  nothing to publish yet")
        lines += [f"  skip (type not in scope) {t}: {n}" for t, n in self.skipped]
        lines.append(f"unpublish orphans: {'yes' if self.unpublish_orphans else 'no'}")
        lines += [f"  bind {m} -> connection '{c}'" for m, c in self.connections.items()]
        return "\n".join(lines)


def load_config(path: Path = ENVIRONMENTS_FILE) -> dict:
    return yaml.safe_load(path.read_text())


def items_in(repository_directory: Path) -> list[tuple[str, str]]:
    """Fabric items in a Git-integration folder: every directory holding a `.platform` file.

    The folder only exists once dev has been synced and merged to main; until then it is empty.
    """
    found = []
    if not repository_directory.is_dir():
        return found
    for platform in sorted(repository_directory.rglob(".platform")):
        meta = json.loads(platform.read_text())["metadata"]
        found.append((meta["type"], meta["displayName"]))
    return found


def plan(environment: str, config: dict | None = None, root: Path = ROOT) -> Plan:
    config = config or load_config()
    envs = config["environments"]
    if environment not in envs:
        raise SystemExit(f"unknown environment '{environment}'; known: {', '.join(envs)}")
    env = envs[environment]
    if env["deployed_by"] != "fabric-cicd":
        raise SystemExit(
            f"'{environment}' is deployed by {env['deployed_by']}, not by this script (ADR 0002)"
        )

    repo_dir = root / config["repository_directory"]
    parameter_file = root / config["parameter_file"]
    if not parameter_file.is_file():
        raise SystemExit(f"parameter file not found: {parameter_file}")

    scope = config["item_types"]
    all_items = items_in(repo_dir)
    items = [i for i in all_items if i[0] in scope]
    skipped = [i for i in all_items if i[0] not in scope]

    # An empty folder would make every prod item an orphan: never prune on an empty plan.
    prune = bool(env.get("unpublish_orphans")) and bool(items)

    return Plan(
        environment=environment,
        workspace=env["workspace"],
        repository_directory=repo_dir,
        parameter_file=parameter_file,
        item_types=scope,
        items=items,
        skipped=skipped,
        unpublish_orphans=prune,
        connections=dict(env.get("semantic_model_connections") or {}),
    )


def resolve_connections(names: dict[str, str], available: list[dict]) -> dict[str, str]:
    """Semantic model -> connection id, from connection display names. Fails on a missing or
    ambiguous name: a model left on SSO would answer people but not the CI check (ADR 0015)."""
    out = {}
    for model, name in names.items():
        ids = [c["id"] for c in available if c.get("displayName") == name]
        if len(ids) != 1:
            raise SystemExit(
                f"connection '{name}' for '{model}': found {len(ids)} visible to the deploying "
                "identity; it must exist once and be shared with it (infra/README.md)"
            )
        out[model] = ids[0]
    return out


def with_bindings(parameters: dict, environment: str, connection_ids: dict[str, str]) -> dict:
    """The parameter file plus fabric-cicd's semantic_model_binding for this run only."""
    if not connection_ids:
        return parameters
    out = dict(parameters)
    out["semantic_model_binding"] = {
        "models": [
            {"semantic_model_name": model, "connection_id": {environment: cid}}
            for model, cid in connection_ids.items()
        ]
    }
    return out


def list_connections(credential) -> list[dict]:  # pragma: no cover - needs a Fabric tenant
    import requests

    token = credential.get_token(FABRIC_SCOPE).token
    url, found = f"{FABRIC_API}/connections", []
    while url:
        r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=60)
        r.raise_for_status()
        body = r.json()
        found += body.get("value", [])
        token_next = body.get("continuationToken")
        url = f"{FABRIC_API}/connections?continuationToken={token_next}" if token_next else None
    return found


def deploy(p: Plan) -> None:  # pragma: no cover - needs a Fabric tenant
    import tempfile

    from azure.identity import AzureCliCredential
    from fabric_cicd import (
        FabricWorkspace,
        append_feature_flag,
        publish_all_items,
        unpublish_all_orphan_items,
    )

    credential = AzureCliCredential()
    parameter_file = p.parameter_file
    if p.connections:
        ids = resolve_connections(p.connections, list_connections(credential))
        params = with_bindings(yaml.safe_load(p.parameter_file.read_text()), p.environment, ids)
        tmp = Path(tempfile.mkdtemp()) / "parameter.yml"
        tmp.write_text(yaml.safe_dump(params, sort_keys=False))
        parameter_file = tmp
        # A failed binding fails the deployment instead of leaving the model on SSO.
        append_feature_flag("enable_strict_semantic_model_binding")

    workspace = FabricWorkspace(
        workspace_name=p.workspace,
        environment=p.environment,
        repository_directory=str(p.repository_directory),
        item_type_in_scope=p.item_types,
        token_credential=credential,
        parameter_file_path=str(parameter_file),
    )
    publish_all_items(workspace)
    if p.unpublish_orphans:
        unpublish_all_orphan_items(workspace)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--environment", required=True)
    parser.add_argument("--dry-run", action="store_true", help="print the plan, deploy nothing")
    args = parser.parse_args(argv)

    p = plan(args.environment)
    print(p.summary())
    if args.dry_run:
        return 0
    if not p.items:
        print("nothing to deploy")
        return 0
    deploy(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
