# infra — Fabric workspaces and deployment

How Fabric items move from the repo to the workspaces ([ADR 0002](../docs/adr/0002-cicd-github-actions.md)).

| Environment | Workspace | Fed from | By |
|---|---|---|---|
| dev | `food-prices-dev` | branch `dev`, folder `fabric/workspace/` | Fabric Git integration (two-way sync) |
| prod | `food-prices-prod` | branch `main`, same folder | `fabric-cicd` in GitHub Actions, after the tests |

A change reaches prod in three steps: commit (or sync from the dev workspace) to `dev`, open a pull request `dev → main`, merge. The `deploy-fabric` job in [`ci.yml`](../.github/workflows/ci.yml) then publishes the items whose type is in scope.

## Files

| File | What it holds |
|---|---|
| [`environments.yaml`](environments.yaml) | Workspaces by name, which branch feeds each, item types `fabric-cicd` may touch, whether prod orphans are removed |
| [`parameter.yml`](parameter.yml) | `fabric-cicd` find-and-replace: the dev ids in the semantic model become the prod ids, resolved at deployment (`$workspace.$id`, `$items.Lakehouse.lh_food_prices.$id`) |
| [`deploy.py`](deploy.py) | `python -m infra.deploy --environment prod [--dry-run]` |

No workspace id, lakehouse id or credential is stored in the repo. Tests ([`tests/test_infra.py`](../tests/test_infra.py)) fail if the parameter file drifts from [`semantic/model.yaml`](../semantic/model.yaml) or holds a hard-coded prod id, and the dry run in CI prints the deployment plan on every pull request.

## One-time setup

The deploy job is off until these steps are done.

**Fabric (admin portal → tenant settings → developer settings)**

1. Allow service principals to call the Fabric public APIs, scoped to a security group that holds only the deployment identity.

**Microsoft Entra ID**

2. Register an application for the deployment (for example `gh-fabric-food-prices-deploy`). Create **no client secret**.
3. Add a federated credential: scenario *GitHub Actions deploying Azure resources*, repository `alejandrocaldentey/fabric-lakehouse-food-prices`, entity *Environment*, name `prod`. Fill in the owner id (161498170) and repository id (1464287764): the token subject is then the immutable `repo:alejandrocaldentey@161498170/fabric-lakehouse-food-prices@1464287764:environment:prod`, so only jobs running in the `prod` environment of this exact repository can sign in, even if a repository with the same name is created later.
4. Put its service principal in the security group of step 1.

**Fabric workspaces**

5. Give the service principal the **Contributor** role on `food-prices-prod` only. It gets no role on `food-prices-dev`.

**GitHub (repository settings)**

6. Environment `prod`: deployment branches limited to `main`; add a required reviewer if every prod deployment should wait for an approval.
7. Repository variables (identifiers, not secrets): `AZURE_CLIENT_ID` (application id), `AZURE_TENANT_ID`. Then `FABRIC_DEPLOY_ENABLED` = `true`.

**First deployment**

8. In `food-prices-dev`, create the lakehouse `lh_food_prices`. Copy the dev workspace id and lakehouse id into `semantic/model.yaml` (`source`) and into the two `find_value` entries of `parameter.yml`; `pytest` checks they match.
9. Generate the semantic model into `fabric/workspace/` on `dev` and sync the dev workspace.
10. Open the pull request `dev → main`; CI shows the plan. Merge: the job publishes the lakehouse first, then the semantic model pointing at the prod lakehouse.

**Data in prod** ([ADR 0015](../docs/adr/0015-load-gold-tables-into-onelake.md))

11. Job `load-onelake` writes the tables of the semantic model as Delta into `lh_food_prices` in `food-prices-prod`, after the live smoke test and any deployment, and on the weekly schedule. Same identity and environment as the deployment; nothing to set up. It needs the tenant setting *Users can access data stored in OneLake with apps external to Fabric* (on by default). After the load it refreshes the model and compares it with the same build (`semantic/check.py`, Execute Queries REST API; tenant setting *Semantic Model Execute Queries REST API*, on by default). `python -m publish.onelake --environment prod --dry-run` prints the targets and `python -m semantic.check --environment prod --dry-run` the DAX.

12. **Fixed identity for the model** (once). In `food-prices-prod`: Workspace settings → Workspace identity → create it, and give it the Contributor role on the workspace. In Manage connections and gateways: new cloud connection `onelake-lh_food_prices-prod-wsi`, type Azure Data Lake Storage Gen2, server `https://onelake.dfs.fabric.microsoft.com`, path `/<prod workspace id>/<prod lakehouse id>/`, authentication *Workspace identity*, SSO off; share it with `gh-fabric-food-prices-deploy` as User. The deployment binds the model to it by name (`semantic_model_connections` in `environments.yaml`).
