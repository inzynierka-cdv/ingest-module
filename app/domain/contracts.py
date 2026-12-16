from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Format = Literal["xlsx", "xls", "csv", "html", "json", "xml", "pdf", "docx", "bin"]


class WebhookConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    secret_env: str
    signature_header: str = "X-Signature"


class SourceContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    description: str = ""
    enabled: bool = True
    connector: str | None = None
    urls: dict[str, str] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)
    expected_formats: list[Format] = Field(default_factory=lambda: ["html"])
    max_bytes: int = 50 * 1024 * 1024
    rate_limit_delay_s: float = 0.0
    blocked_markers: list[str] = Field(default_factory=list)
    # content: bytes already landed for the source are skipped, whatever URL served them.
    # content_and_url: skipped only when they were landed from the same URL; from another URL they land once more,
    # as a copy (status landed_copy), so that the loader learns which content that URL serves. For documents that
    # institutions upload once per call under new addresses (the same criteria PDF for three calls).
    dedupe: Literal["content", "content_and_url"] = "content"
    webhook: WebhookConfig | None = None

    @field_validator("expected_formats")
    @classmethod
    def _non_empty_formats(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("expected_formats must not be empty")
        return v

    @model_validator(mode="after")
    def _has_entrypoint(self) -> "SourceContract":
        if self.connector is None and self.webhook is None:
            raise ValueError(f"contract {self.name!r} needs a connector (pull) or webhook (push)")
        return self


class ContractError(Exception):
    pass
