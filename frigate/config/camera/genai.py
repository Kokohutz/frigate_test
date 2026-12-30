from enum import Enum
from typing import Any, Self

from pydantic import Field, model_validator

from frigate.util.env import EnvString

from ..base import FrigateBaseModel

__all__ = [
    "AnthropicApiEnum",
    "GenAIAccountConfig",
    "GenAIAccountLimits",
    "GenAIConfig",
    "GenAIProviderEnum",
    "GenAIRoleEnum",
    "GenAIRouterConfig",
    "GenAIRouterStrategyEnum",
]


class GenAIProviderEnum(str, Enum):
    openai = "openai"
    azure_openai = "azure_openai"
    gemini = "gemini"
    ollama = "ollama"
    llamacpp = "llamacpp"
    anthropic = "anthropic"
    glm = "glm"
    qwen = "qwen"
    zai = "zai"
    # spreads requests over several accounts listed under `router`
    router = "router"


class AnthropicApiEnum(str, Enum):
    chat = "chat"
    agent_sdk = "agent_sdk"


class GenAIRoleEnum(str, Enum):
    chat = "chat"
    descriptions = "descriptions"
    embeddings = "embeddings"
    transcribe = "transcribe"


# Providers that can accept audio input for the transcribe role. Ollama has no
# audio input support, so claiming the role there would fail at request time.
TRANSCRIBE_CAPABLE_PROVIDERS = {
    GenAIProviderEnum.openai,
    GenAIProviderEnum.azure_openai,
    GenAIProviderEnum.gemini,
    GenAIProviderEnum.llamacpp,
}


class GenAIRouterStrategyEnum(str, Enum):
    priority = "priority"
    round_robin = "round_robin"
    least_used = "least_used"


class GenAIAccountLimits(FrigateBaseModel):
    requests_per_minute: int | None = Field(
        default=None,
        ge=1,
        title="Requests per minute",
        description="Most requests this account may take in any 60 seconds. Leave empty for no limit.",
    )
    requests_per_day: int | None = Field(
        default=None,
        ge=1,
        title="Requests per day",
        description="Most requests this account may take per day (resets at midnight UTC). Leave empty for no limit.",
    )


class GenAIAccountConfig(FrigateBaseModel):
    """One account or endpoint in a router pool."""

    name: str = Field(
        default="",
        title="Name",
        description="Label shown in status and logs. Defaults to provider-number.",
        pattern=r"^[A-Za-z0-9_.-]*$",
    )
    enabled: bool = Field(
        default=True,
        title="Enabled",
        description="Turn this account off without removing it.",
    )
    provider: GenAIProviderEnum = Field(
        title="Provider",
        description="The provider this account belongs to (anything except router).",
    )
    # left out means chat, so it isn't written into the config of other providers
    anthropic_api: AnthropicApiEnum | None = Field(
        default=None,
        title="Connection to Claude",
        description="How to reach Claude, for the provider anthropic: directly over the chat API (chat), or through the Claude Agent SDK (agent_sdk), which is an extra download. Both need an API key.",
    )
    api_key: EnvString | None = Field(
        default=None,
        title="API key",
        description="API key for this account. Use an environment variable such as {FRIGATE_GEMINI_KEY_1}.",
    )
    base_url: str | None = Field(
        default=None,
        title="Base URL",
        description="Base URL for self-hosted or compatible endpoints.",
    )
    model: str = Field(
        default="",
        title="Model",
        description="Model to use on this account.",
    )
    limits: GenAIAccountLimits = Field(
        default_factory=GenAIAccountLimits,
        title="Limits",
        description="Request limits for this account; the router skips it once one is reached.",
    )
    provider_options: dict[str, Any] = Field(
        default={},
        title="Provider options",
        description="Additional provider-specific options.",
        json_schema_extra={"additionalProperties": {}},
    )
    runtime_options: dict[str, Any] = Field(
        default={},
        title="Runtime options",
        description="Runtime options passed on each call to this account.",
        json_schema_extra={"additionalProperties": {}},
    )

    @model_validator(mode="after")
    def validate_not_nested(self) -> Self:
        if self.provider == GenAIProviderEnum.router:
            raise ValueError("A router account cannot itself be a router.")
        return self


class GenAIRouterConfig(FrigateBaseModel):
    strategy: GenAIRouterStrategyEnum = Field(
        default=GenAIRouterStrategyEnum.priority,
        title="Strategy",
        description="priority: first account in the list with room (put local or free first). round_robin: take turns. least_used: the account with the most of its daily limit left.",
    )
    cooldown_seconds: int = Field(
        default=60,
        ge=5,
        le=3600,
        title="Cooldown",
        description="How long a failing account is skipped. Doubles on each further failure, up to an hour.",
    )
    max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        title="Max attempts",
        description="Accounts tried for one request before giving up.",
    )
    accounts: list[GenAIAccountConfig] = Field(
        default_factory=list,
        title="Accounts",
        description="Accounts or endpoints to spread requests over.",
    )

    @model_validator(mode="after")
    def name_accounts(self) -> Self:
        seen: dict[str, int] = {}
        for account in self.accounts:
            if not account.name:
                seen[account.provider.value] = seen.get(account.provider.value, 0) + 1
                account.name = (
                    f"{account.provider.value}-{seen[account.provider.value]}"
                )
        names = [a.name for a in self.accounts]
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(
                f"Router account names must be unique: {', '.join(duplicates)}"
            )
        return self


class GenAIConfig(FrigateBaseModel):
    """Primary GenAI Config to define GenAI Provider."""

    api_key: EnvString | None = Field(
        default=None,
        title="API key",
        description="API key required by some providers (can also be set via environment variables).",
    )
    base_url: str | None = Field(
        default=None,
        title="Base URL",
        description="Base URL for self-hosted or compatible providers (for example an Ollama instance).",
    )
    model: str = Field(
        default="",
        title="Model",
        description="The model to use from the provider for generating descriptions or summaries.",
    )
    provider: GenAIProviderEnum = Field(
        title="Provider",
        description="The GenAI provider to use (for example: ollama, gemini, openai).",
    )
    # left out means chat, so it isn't written into the config of other providers
    anthropic_api: AnthropicApiEnum | None = Field(
        default=None,
        title="Connection to Claude",
        description="How to reach Claude, for the provider anthropic: directly over the chat API (chat), or through the Claude Agent SDK (agent_sdk), which is an extra download. Both need an API key.",
    )
    roles: list[GenAIRoleEnum] = Field(
        default_factory=lambda: [
            GenAIRoleEnum.embeddings,
            GenAIRoleEnum.descriptions,
            GenAIRoleEnum.chat,
        ],
        title="Roles",
        description="GenAI roles (chat, descriptions, embeddings, transcribe); one provider per role. Only chat, descriptions, and embeddings are granted by default; transcribe must be listed explicitly.",
    )
    pictures_by: str | None = Field(
        default=None,
        title="Pictures described by",
        description="Name of another provider that looks at the pictures. This one only gets its text then, so a model that can't see can still do its roles, or pictures can stay with a model in your network.",
    )
    provider_options: dict[str, Any] = Field(
        default={},
        title="Provider options",
        description="Additional provider-specific options to pass to the GenAI client.",
        json_schema_extra={"additionalProperties": {}},
    )
    runtime_options: dict[str, Any] = Field(
        default={},
        title="Runtime options",
        description="Runtime options passed to the provider for each inference call.",
        json_schema_extra={"additionalProperties": {}},
    )
    router: GenAIRouterConfig | None = Field(
        default=None,
        title="Router",
        description="With provider router: the accounts to spread requests over and how to pick one.",
    )

    @model_validator(mode="after")
    def validate_router(self) -> Self:
        if self.provider == GenAIProviderEnum.router:
            enabled = [
                a for a in (self.router.accounts if self.router else []) if a.enabled
            ]
            if not enabled:
                raise ValueError(
                    "A router needs at least one enabled account under router.accounts."
                )
            if GenAIRoleEnum.transcribe in self.roles and not any(
                a.provider in TRANSCRIBE_CAPABLE_PROVIDERS for a in enabled
            ):
                raise ValueError(
                    "No account in this router supports audio input, so it cannot "
                    "be given the 'transcribe' role."
                )
        elif self.router is not None:
            raise ValueError("router settings only apply with provider: router.")
        return self

    @model_validator(mode="after")
    def validate_transcribe_provider(self) -> Self:
        """Reject the transcribe role on providers that cannot accept audio input."""
        if (
            GenAIRoleEnum.transcribe in self.roles
            and self.provider != GenAIProviderEnum.router
            and self.provider not in TRANSCRIBE_CAPABLE_PROVIDERS
        ):
            raise ValueError(
                f"GenAI provider '{self.provider.value}' does not support audio input "
                "and cannot be given the 'transcribe' role."
            )

        return self
