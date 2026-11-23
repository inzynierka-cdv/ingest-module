from pathlib import Path

import yaml
from pydantic import ValidationError

from app.domain.contracts import ContractError, Format, SourceContract, WebhookConfig

__all__ = [
    "ContractError",
    "Format",
    "SourceContract",
    "WebhookConfig",
    "load_contracts",
]


def load_contracts(directory: Path) -> dict[str, SourceContract]:
    contracts: dict[str, SourceContract] = {}
    paths = [*directory.glob("*.yaml"), *directory.glob("*.yml")]
    for path in sorted(paths):
        with path.open(encoding="utf-8") as fh:
            try:
                raw = yaml.safe_load(fh)
            except yaml.YAMLError as exc:
                raise ContractError(f"{path}: {exc}") from exc
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ContractError(f"{path}: contract must be a mapping")
        try:
            contract = SourceContract.model_validate(raw)
        except ValidationError as exc:
            raise ContractError(f"{path}: {exc}") from exc
        if contract.name in contracts:
            raise ContractError(f"{path}: duplicate source name {contract.name!r}")
        contracts[contract.name] = contract
    return contracts
