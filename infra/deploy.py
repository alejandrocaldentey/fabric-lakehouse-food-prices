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
    )


def deploy(p: Plan) -> None:  # pragma: no cover - needs a Fabric tenant
    from azure.identity import AzureCliCredential
    from fabric_cicd import FabricWorkspace, publish_all_items, unpublish_all_orphan_items

    workspace = FabricWorkspace(
        workspace_name=p.workspace,
        environment=p.environment,
        repository_directory=str(p.repository_directory),
        item_type_in_scope=p.item_types,
        token_credential=AzureCliCredential(),
        parameter_file_path=str(p.parameter_file),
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
