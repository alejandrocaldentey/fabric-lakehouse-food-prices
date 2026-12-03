import json
import shutil

import pytest
import yaml

from infra import deploy
from semantic import build as semantic_build

PARAMETERS = yaml.safe_load((deploy.ROOT / "infra" / "parameter.yml").read_text())


def _item(folder, item_type, name):
    folder.mkdir(parents=True)
    (folder / ".platform").write_text(
        json.dumps({"metadata": {"type": item_type, "displayName": name}})
    )


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "infra").mkdir()
    shutil.copy(deploy.ROOT / "infra" / "parameter.yml", tmp_path / "infra" / "parameter.yml")
    return tmp_path


def test_parameter_find_values_are_the_ids_in_the_semantic_model():
    source = yaml.safe_load(semantic_build.MODEL_SPEC.read_text())["source"]
    find_values = {p["find_value"] for p in PARAMETERS["find_replace"]}
    assert find_values == {source["workspace_id"], source["lakehouse_id"]}


def test_every_cicd_environment_has_a_replacement_for_every_parameter():
    config = deploy.load_config()
    cicd = {n for n, e in config["environments"].items() if e["deployed_by"] == "fabric-cicd"}
    assert cicd == {"prod"}
    for p in PARAMETERS["find_replace"]:
        assert cicd <= set(p["replace_value"]), p["find_value"]


def test_no_prod_id_is_stored_in_the_repo():
    for p in PARAMETERS["find_replace"]:
        for value in p["replace_value"].values():
            assert value.startswith("$"), f"hard-coded id for {p['find_value']}"


def test_lakehouse_named_in_parameters_is_the_one_the_model_reads():
    source = yaml.safe_load(semantic_build.MODEL_SPEC.read_text())["source"]
    lakehouse = source["expression"].removeprefix("DirectLake - ")
    refs = [v for p in PARAMETERS["find_replace"] for v in p["replace_value"].values()]
    assert f"$items.Lakehouse.{lakehouse}.$id" in refs


def test_dev_is_not_deployed_by_the_script():
    with pytest.raises(SystemExit, match="git-integration"):
        deploy.plan("dev")


def test_unknown_environment_fails():
    with pytest.raises(SystemExit, match="unknown environment"):
        deploy.plan("test")


def test_empty_repository_directory_never_prunes_prod(repo):
    p = deploy.plan("prod", root=repo)
    assert p.items == []
    assert p.unpublish_orphans is False


def test_items_in_scope_are_published_and_others_skipped(repo):
    ws = repo / "fabric" / "workspace"
    _item(ws / "lh_food_prices.Lakehouse", "Lakehouse", "lh_food_prices")
    _item(ws / "FoodPriceTransmission.SemanticModel", "SemanticModel", "Food price transmission")
    _item(ws / "Scratch.Notebook", "Notebook", "Scratch")

    p = deploy.plan("prod", root=repo)

    assert p.items == [
        ("SemanticModel", "Food price transmission"),
        ("Lakehouse", "lh_food_prices"),
    ]
    assert p.skipped == [("Notebook", "Scratch")]
    assert p.unpublish_orphans is True
    assert "skip (type not in scope) Notebook: Scratch" in p.summary()


def test_dry_run_needs_no_credentials(capsys):
    assert deploy.main(["--environment", "prod", "--dry-run"]) == 0
    assert "workspace 'food-prices-prod'" in capsys.readouterr().out


def test_prod_model_is_bound_to_a_named_connection_not_an_id():
    p = deploy.plan("prod")
    assert p.connections == {"Food price transmission": "onelake-lh_food_prices-prod-wsi"}
    assert "bind Food price transmission -> connection" in p.summary()


def test_connection_ids_are_resolved_by_name_and_must_be_unique():
    available = [
        {"id": "c1", "displayName": "onelake-lh_food_prices-prod-wsi"},
        {"id": "c2", "displayName": "other"},
    ]
    names = {"Food price transmission": "onelake-lh_food_prices-prod-wsi"}
    assert deploy.resolve_connections(names, available) == {"Food price transmission": "c1"}
    with pytest.raises(SystemExit, match="found 0"):
        deploy.resolve_connections(names, available[1:])
    with pytest.raises(SystemExit, match="found 2"):
        deploy.resolve_connections(names, [available[0], {**available[0], "id": "c3"}])


def test_bindings_are_added_for_the_run_without_touching_the_file():
    params = deploy.with_bindings(PARAMETERS, "prod", {"Food price transmission": "c1"})
    assert params["semantic_model_binding"] == {
        "models": [
            {"semantic_model_name": "Food price transmission", "connection_id": {"prod": "c1"}}
        ]
    }
    assert params["find_replace"] == PARAMETERS["find_replace"]
    assert "semantic_model_binding" not in PARAMETERS
    assert deploy.with_bindings(PARAMETERS, "prod", {}) is PARAMETERS
