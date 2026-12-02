"""Tenant-scoped connection queries used by the AIP backend integration."""

from dataclasses import dataclass, field
from typing import Protocol

from graphon.model_runtime.entities.model_entities import ModelType


class ConnectionUnavailableError(ValueError):
    """A connection cannot be represented by the gateway's current URL/token contract."""


@dataclass(frozen=True, slots=True)
class ResourceConnection:
    """A resolved upstream connection whose secrets stay on the server-to-server path."""

    url: str = field(repr=False)
    token: str | None = field(repr=False)


class ResourceConnectionQuery(Protocol):
    def model(
        self, *, tenant_id: str, provider: str, model: str, model_type: ModelType = ModelType.LLM
    ) -> ResourceConnection:
        """Resolve a tenant's configured model connection or raise ValueError when unsupported."""
        ...

    def mcp(self, *, tenant_id: str, provider_id: str) -> ResourceConnection:
        """Resolve a tenant-owned MCP connection or raise ValueError when unsupported or absent."""
        ...
