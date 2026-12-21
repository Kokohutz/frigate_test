from pydantic import Field

from .base import FrigateBaseModel

__all__ = ["McpConfig"]


class McpConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable MCP server",
        description="Expose Frigate's tools (search detections, live context, recaps, exports, camera state) to AI agents over the Model Context Protocol at /api/mcp on the authenticated port. Clients sign in with an agent token created in the UI.",
    )
    max_token_days: int = Field(
        default=90,
        ge=1,
        le=365,
        title="Maximum agent token lifetime",
        description="Longest lifetime, in days, an administrator can give an MCP agent token.",
    )
