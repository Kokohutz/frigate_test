"""GenAI client manager for Frigate.

Manages GenAI provider clients from Frigate config. Clients are created lazily
on first access so that providers whose roles are never used (e.g. chat when
no chat feature is active) are never initialized.
"""

import logging
from typing import TYPE_CHECKING, Any

from frigate.config import FrigateConfig
from frigate.config.camera.genai import GenAIConfig, GenAIRoleEnum
from frigate.genai.local import without_cloud

if TYPE_CHECKING:
    from frigate.genai import GenAIClient

logger = logging.getLogger(__name__)


def name_models(config: GenAIConfig) -> str:
    """Name the model of a provider, or for a pool those of the accounts in use."""
    if config.model or config.router is None:
        return config.model

    return ", ".join(
        dict.fromkeys(
            account.model
            for account in config.router.accounts
            if account.enabled and account.model
        )
    )


class GenAIClientManager:
    """Manages GenAI provider clients from Frigate config."""

    def __init__(self, config: FrigateConfig) -> None:
        self.update_config(config)

    def update_config(self, config: FrigateConfig) -> None:
        """Store provider configs and build the role→name mapping.

        Called from __init__ and can be called again when config is reloaded.
        Clients are not created here; they are instantiated lazily on first
        access via a role property or list_models().
        """
        configs = {name: cfg for name, cfg in config.genai.items() if cfg.provider}

        self._local_mode: bool = config.local_mode
        self._configs: dict[str, GenAIConfig] = configs
        self._role_map: dict[GenAIRoleEnum, str] = {
            role: name for name, cfg in configs.items() for role in cfg.roles
        }
        self._blocked: set[str] = set()
        # Other threads may ask for a client meanwhile. This has to come last, so that
        # nobody can put one of the old settings among the new ones
        self._clients: dict[str, GenAIClient] = {}

    def _get_client(self, name: str) -> "GenAIClient | None":
        """Return the client for *name*, creating it on first access."""
        clients = self._clients

        if name in clients:
            client = clients[name]
            client.ensure_provider()
            return client

        genai_cfg = self._configs.get(name)

        if genai_cfg is not None and self._local_mode:
            genai_cfg = self._without_cloud(name, genai_cfg)

        if genai_cfg is None:
            return None

        from frigate.genai import get_provider

        try:
            client = get_provider(genai_cfg.provider)(genai_cfg)
        except Exception as e:
            logger.exception(
                "Failed to create GenAI client for provider %s: %s",
                genai_cfg.provider,
                e,
            )
            return None

        if clients is not self._clients:
            # that took a moment, and the settings have changed meanwhile
            return self._get_client(name)

        if helper := genai_cfg.pictures_by:
            from frigate.genai.helped import HelpedClient

            client = HelpedClient(client, lambda: self._get_client(helper))

        clients[name] = client
        return client

    def get_client(self, name: str) -> "GenAIClient | None":
        """Return the client of a provider, whatever its roles are."""
        return self._get_client(name)

    def _without_cloud(self, name: str, genai_cfg: GenAIConfig) -> GenAIConfig | None:
        """Get what local mode leaves of a provider, or None if that's nothing."""
        nearby = without_cloud(genai_cfg)

        if nearby is None and name not in self._blocked:
            self._blocked.add(name)
            logger.info(
                "Local mode is on, and GenAI provider %s isn't in your network, so "
                "it isn't used",
                name,
            )

        return nearby

    def explain_blocked(self, role: GenAIRoleEnum) -> str | None:
        """Explain why local mode doesn't allow to use the provider for a role.

        Returns:
            None if that isn't the reason why there's no client
        """
        name = self._role_map.get(role)

        if name is None or not self._local_mode:
            return None

        # descriptions are nothing without pictures, while a chat can go on
        if role == GenAIRoleEnum.descriptions and self._configs[name].pictures_by:
            names = [name, self._configs[name].pictures_by]
        else:
            names = [name]

        name = next(
            (n for n in names if n and without_cloud(self._configs[n]) is None), None
        )

        if name is None:
            return None

        return f"Local mode is on, and {name} isn't in your network"

    @property
    def chat_client(self) -> "GenAIClient | None":
        """Client configured for the chat role (e.g. chat with function calling)."""
        name = self._role_map.get(GenAIRoleEnum.chat)
        return self._get_client(name) if name else None

    @property
    def description_client(self) -> "GenAIClient | None":
        """Client configured for the descriptions role (e.g. review descriptions, object descriptions)."""
        name = self._role_map.get(GenAIRoleEnum.descriptions)
        return self._get_client(name) if name else None

    @property
    def embeddings_client(self) -> "GenAIClient | None":
        """Client configured for the embeddings role."""
        name = self._role_map.get(GenAIRoleEnum.embeddings)
        return self._get_client(name) if name else None

    @property
    def transcribe_client(self) -> "GenAIClient | None":
        """Client configured for the transcribe role."""
        name = self._role_map.get(GenAIRoleEnum.transcribe)
        return self._get_client(name) if name else None

    def role_info(self) -> dict[str, dict[str, Any]]:
        """Return the model selected for each configured role and its context size.

        Only reads state the client saved when it initialized, so unlike
        list_models() this does not ask the provider for its catalog.
        """
        result: dict[str, dict[str, Any]] = {}

        for role, name in self._role_map.items():
            client = self._get_client(name)

            if not client:
                continue

            result[role.value] = {
                "name": name,
                # what the client has, as local mode can leave out some accounts
                "model": name_models(client.genai_config),
                "context_size": client.get_context_size(),
            }

        return result

    def list_models(self) -> dict[str, dict[str, Any]]:
        """Return per-entry model lists and capabilities, keyed by config entry name."""
        result: dict[str, dict[str, Any]] = {}
        for name, genai_cfg in self._configs.items():
            client = self._get_client(name)
            if not client:
                continue
            result[name] = {
                "models": client.list_models(),
                "roles": [r.value for r in genai_cfg.roles],
                "supports_toggleable_thinking": client.supports_toggleable_thinking,
                "supports_embeddings": client.supports_embeddings,
                "supports_transcription": client.supports_transcription,
                # Capabilities of the configured model are above; this maps every
                # model the provider serves to its own, so the UI can react to a
                # model selected but not yet saved. Empty when the provider
                # cannot report capabilities without loading a model.
                "model_capabilities": client.list_model_capabilities(),
            }
        return result
