from pathlib import Path

import pytest
from pydantic import ValidationError

from app.contracts import ContractError, SourceContract, load_contracts


def test_load_repo_contracts(settings):
    contracts = load_contracts(settings.contracts_dir)
    assert {"xlsx", "portal", "feng", "govpl", "sedia", "bzp", "ted", "example_push"} <= set(contracts)
    assert contracts["xlsx"].connector == "mfipr_xlsx"
    assert contracts["portal"].params["filters"] == ["3762=1197", "3762=1198"]
    assert contracts["portal"].params["facets"] == [{"group": "3756", "name": "beneficiary"}]
    assert contracts["feng"].params["documents"][0]["dataset"] == "feng_harmonogram"
    assert contracts["govpl"].connector == "govpl"
    assert contracts["sedia"].params["searches"][1]["dataset"] == "sedia_type8"
    assert contracts["bzp"].params["notice_types"] == ["ContractNotice"]
    assert contracts["ted"].params["scope"] == "ACTIVE"
    assert contracts["example_push"].enabled is False
    assert contracts["example_push"].webhook.secret_env == "WEBHOOK_SECRET_EXAMPLE"


def test_contract_requires_entrypoint():
    with pytest.raises(ValidationError):
        SourceContract(name="empty")


def test_duplicate_contract_names(tmp_path: Path):
    (tmp_path / "a.yaml").write_text("name: x\nconnector: mfipr_xlsx\nexpected_formats: [html]\n", encoding="utf-8")
    (tmp_path / "b.yaml").write_text("name: x\nconnector: feng\nexpected_formats: [xlsx]\n", encoding="utf-8")
    with pytest.raises(ContractError, match="duplicate"):
        load_contracts(tmp_path)
