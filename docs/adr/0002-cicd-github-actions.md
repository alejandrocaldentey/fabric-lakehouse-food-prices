# ADR 0002 — CI/CD: two Fabric environments, Git integration for dev, fabric-cicd for prod

- **Status:** Accepted — signed off by Alejandro Caldentey on 2026-12-03 (revises the version accepted on 2026-11-19)
- **Date:** 2026-12-03
- **Deciders:** Alejandro Caldentey

## Context

The first version of this ADR chose GitHub Actions + `fabric-cicd` over Azure DevOps and over Fabric deployment pipelines, with a dev workspace synced by Git integration and test and prod deployed from `main`. That choice of tooling stands. Setting up the real workspaces raised three questions it left open:

1. **How many environments.** The platform runs on one Fabric capacity (a 60-day trial, then F2 paused outside runs) and has one developer. A test workspace with no second reviewer and no separate data adds items to keep in sync and nothing to sign off.
2. **Which branch the dev workspace syncs with.** Git integration is two-way: an edit made in the Fabric UI is committed to the connected branch. If that branch were `main`, the UI would be a way to change prod's source without a pull request.
3. **How the pipeline signs in to Fabric.** A service principal with a client secret means a credential stored in GitHub that expires and leaks like any password.

A constraint shapes question 2: the semantic model reads the lakehouse through a OneLake path holding the workspace id and the lakehouse id ([ADR 0013](0013-direct-lake-semantic-model.md)). Whatever moves the model to prod has to rewrite those ids.

## Options considered

### Environments

| Option | Pros | Cons |
|---|---|---|
| dev / test / prod | The textbook path; a stage to test with production-like data | Three workspaces on one capacity, no second reviewer, test data = dev data |
| **dev / prod** | Every item has one place to be built and one to be served; promotion is a pull request | No stage between a merge and prod: the tests in CI and the review are the gate |
| One workspace | Simplest | No isolation: an edit is live on save |

### Promotion dev → prod

| Option | Rewrites the OneLake ids | Reviewable | Notes |
|---|---|---|---|
| Git integration on both workspaces (prod connected to `main`) | No — prod's model would point at the dev lakehouse | Yes | Sync is a manual "update all" or an API call |
| Fabric deployment pipelines | Yes, with deployment rules | No — rules and history live in the Fabric UI | Native, low-code; hard to test |
| **`fabric-cicd` from GitHub Actions after merge to `main`** | Yes, with a parameter file resolved at run time | Yes, every change and every deployment log is public | Open-source library; pinned to a major version |

### Pipeline identity

| Option | Stored credential | Rotation | Notes |
|---|---|---|---|
| Service principal + client secret | Yes, a GitHub secret | Manual, at expiry | Works with any runner |
| **Service principal + federated credential (OIDC)** | None: GitHub issues a short-lived token that Entra ID trusts for one repo and one environment | Nothing to rotate | Needs `id-token: write` and the `prod` environment as the token subject |
| Managed identity on a self-hosted runner | None | Nothing to rotate | A VM to run and patch: out of scope for a public demo |

## Decision

- **Two environments:** `food-prices-dev` and `food-prices-prod`, on the same capacity.
- **`dev` is the integration branch.** The dev workspace syncs with branch `dev`, folder `fabric/workspace/`. Changes reach `main` only through a pull request `dev → main`, which runs the full CI.
- **Prod is deployed by `fabric-cicd`** in the `deploy-fabric` job of [`ci.yml`](../../.github/workflows/ci.yml): on `main`, after the tests, only when `fabric/workspace/` or `infra/` changed, inside the GitHub environment `prod`.
- **The ids are rewritten at deployment, not stored.** [`infra/parameter.yml`](../../infra/parameter.yml) maps the dev ids committed by Git integration to `$workspace.$id` and `$items.Lakehouse.lh_food_prices.$id`, which `fabric-cicd` resolves in the target workspace. A test fails if the parameter file drifts from the semantic model spec or holds a hard-coded id.
- **OIDC, no secret.** The pipeline signs in with a federated credential bound to the immutable subject `repo:alejandrocaldentey@161498170/fabric-lakehouse-food-prices@1464287764:environment:prod`: owner and repository ids, not only names, so a repository recreated under the same name cannot sign in. GitHub issues this format by default for repositories created after 2026-07-15. The service principal is Contributor on the prod workspace only.
- **Narrow scope.** [`infra/environments.yaml`](../../infra/environments.yaml) lists the item types `fabric-cicd` may touch (today Lakehouse and SemanticModel). Prod items missing from the repo are removed, except when the folder is empty, so an empty commit can never wipe prod.

Setup steps: [`infra/README.md`](../../infra/README.md).

## Cost per scenario

No new line item in [`cost/model.yaml`](../../cost/model.yaml): both workspaces share the costed capacity, GitHub Actions is free for a public repo, and app registrations and federated credentials have no charge.

| Scenario | Environments | What a deployment costs | Identity |
|---|---|---|---|
| Demo / PoC (trial, then F2 paused outside runs) | dev / prod on one capacity | Metadata calls only: seconds of CU, negligible next to a pipeline run. The capacity must be running to deploy | OIDC, one app registration |
| SME (F8, always on) | dev / prod; add **test** when a second developer or a business tester joins | Same; deployments wait for the capacity, never the other way round | Same; a required reviewer on the `prod` environment |
| Enterprise (F64, 10 TB+) | dev / test / prod, feature workspaces per branch, prod on its **own capacity** so a test load cannot throttle reports | A second capacity is the real cost of isolation: size it from the Capacity Metrics app, not from this table | OIDC per environment; Azure DevOps if the client mandates it — the same script runs there |

## Consequences

- ✅ Prod changes only through a reviewed merge; the dev workspace stays editable in the UI without touching prod's source.
- ✅ No credential stored in GitHub and none to rotate.
- ✅ No workspace or lakehouse id in the repo or in CI settings: workspaces are addressed by name.
- ✅ CI prints the deployment plan on every pull request without credentials.
- ⚠️ Two writers on branch `dev`: Fabric commits from the UI, generators commit TMDL. CI runs on `dev` too, so a UI edit to a generated file fails the `--check` step instead of drifting silently.
- ⚠️ No test stage: a bad merge reaches prod. Mitigations are the tests, the plan in the pull request and, if wanted, a required reviewer on `prod`.
- ⚠️ A lakehouse deployed by `fabric-cicd` is created empty; prod data comes from the prod pipeline run, not from dev.
- ⚠️ `fabric-cicd` is a young library; it is pinned below the next major version.

## When we would revisit

- A second developer or a business tester → add a test workspace (or one feature workspace per branch).
- A client mandates Azure DevOps or approval gates tied to Azure Boards → move the job; the script does not change.
- The trial ends (around 30-Jan-2027) → keep the two workspaces on an F2 that is paused outside runs, or let them lapse.
- Fabric deployment pipelines become reviewable as code, with rules that can be tested → compare again.
