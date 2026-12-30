from typing import Any

from pydantic import BaseModel, Field

from frigate.config import GenAIProviderEnum
from frigate.config.camera.genai import AnthropicApiEnum


class AppConfigSetBody(BaseModel):
    requires_restart: int = 1
    update_topic: str | None = None
    # for changes to several sections, which are saved together or not at all
    update_topics: list[str] = Field(default_factory=list)
    config_data: dict[str, Any] | None = None
    skip_save: bool = False
    # paths rewritten whole, so a map saves in the order sent
    replace_paths: list[str] = Field(default_factory=list)
    # answers with the config_data that takes the changes back, and leaves no section
    # behind that has become empty
    undoable: bool = False


class GenAIProbeBody(BaseModel):
    provider: GenAIProviderEnum
    name: str | None = None
    api_key: str | None = None
    base_url: str | None = None
    provider_options: dict[str, Any] = Field(default_factory=dict)
    anthropic_api: AnthropicApiEnum | None = None


class AppPutPasswordBody(BaseModel):
    password: str
    old_password: str | None = None


class AppPostUsersBody(BaseModel):
    username: str
    password: str
    role: str | None = "viewer"


class AppPostLoginBody(BaseModel):
    user: str
    password: str
    keep_logged_in: bool = Field(
        default=False,
        description="Stay logged in for auth.keep_logged_in_days after the last use, instead of auth.session_length",
    )


class AppPost2FAVerifyBody(BaseModel):
    challenge: str = Field(..., description="Challenge token from /login response")
    code: str = Field(..., description="6-digit TOTP code or XXXX-XXXX-XXXX recovery")


class AppPost2FAEnableBody(BaseModel):
    code: str = Field(..., description="6-digit TOTP code to confirm enrollment")


class AppPutRoleBody(BaseModel):
    role: str


class CameraSetBody(BaseModel):
    value: str = Field(..., description="The value to set for the feature")


class MediaSyncBody(BaseModel):
    dry_run: bool = Field(
        default=True, description="If True, only report orphans without deleting them"
    )
    media_types: list[str] = Field(
        default=["all"],
        description="Types of media to sync: 'all', 'event_snapshots', 'event_thumbnails', 'review_thumbnails', 'previews', 'exports', 'recordings'",
    )
    force: bool = Field(
        default=False, description="If True, bypass safety threshold checks"
    )
    verbose: bool = Field(
        default=False,
        description="If True, write full orphan file list to disk",
    )
