---
id: mcp
title: AI agents (MCP)
---

import NavPath from "@site/src/components/NavPath";

Frigate can act as a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server, so AI agents can work with your cameras. An agent built with the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk), Claude Code, or any other MCP client can search past detections, look at a camera live, summarize what happened while you were away and, if you allow it, change camera settings or save clips.

The agent gets the same tools as Frigate's built-in chat. Frigate does not need a GenAI provider for this: the agent brings its own model.

## Turning it on

Go to <NavPath path="Settings > Enrichments > AI agents (MCP)" /> and turn on the MCP server. The change takes effect immediately. In the config file it is:

```yaml
mcp:
  enabled: true
  # longest lifetime an admin can give an agent token, in days (1-365)
  max_token_days: 90
```

The endpoint is `https://<frigate-host>:8971/api/mcp`. It only exists on the authenticated port. Never point an agent at port 5000: that port skips authentication and must not be reachable from your network.

## Agent tokens

An agent signs in as a Frigate user, with a token you create on the same settings page:

1. Create a user for the agent under <NavPath path="Settings > Users > Users" />. Give it the `viewer` role, or a [custom role](../configuration/authentication.md) that only includes the cameras the agent needs.
2. On the **AI agents (MCP)** page, pick that user and a lifetime, then select **Create token**.
3. Copy the token. It is shown once.

What the token can do:

- It only works for `/api/mcp`. It cannot open the Frigate UI or any other API route, so a leaked token exposes less than a password would.
- The agent sees the cameras its user is allowed to see.
- Viewer users get the read-only tools. Admin users also get the tools that change something: turning camera features on and off, camera watches, and exports.

A token stops working when it expires, when its user's password changes, when the user is deleted, or when the MCP server is turned off. There is no list of issued tokens; to revoke the tokens of one agent, change that user's password.

Each token creation is recorded in the audit log (`mcp_token_created`).

## Connecting an agent

Keep the token in an environment variable rather than in code or config files:

```bash
export FRIGATE_MCP_TOKEN=<token>
```

### Claude Agent SDK (Python)

```python
import asyncio, os
from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

options = ClaudeAgentOptions(
    mcp_servers={
        "frigate": {
            "type": "http",
            "url": "https://frigate.example.com:8971/api/mcp",
            "headers": {"Authorization": f"Bearer {os.environ['FRIGATE_MCP_TOKEN']}"},
        }
    },
    # auto-approve every Frigate tool this token can use
    allowed_tools=["mcp__frigate"],
)

async def main():
    async for message in query(
        prompt="What happened at the front door today?", options=options
    ):
        if isinstance(message, ResultMessage):
            print(message.result)

asyncio.run(main())
```

### Claude Agent SDK (TypeScript)

```ts
import { query } from "@anthropic-ai/claude-agent-sdk";

for await (const message of query({
  prompt: "What happened at the front door today?",
  options: {
    mcpServers: {
      frigate: {
        type: "http",
        url: "https://frigate.example.com:8971/api/mcp",
        headers: { Authorization: `Bearer ${process.env.FRIGATE_MCP_TOKEN}` },
      },
    },
    allowedTools: ["mcp__frigate"],
  },
})) {
  if (message.type === "result" && message.subtype === "success") {
    console.log(message.result);
  }
}
```

With an admin token, consider leaving the tools that change something out of `allowedTools`, so the agent has to ask before using them.

### Claude Code

```bash
claude mcp add-json frigate '{"type":"http","url":"https://frigate.example.com:8971/api/mcp","headers":{"Authorization":"Bearer ${FRIGATE_MCP_TOKEN}"}}'
```

The single quotes keep `${FRIGATE_MCP_TOKEN}` literal, so Claude Code stores the reference and reads the token from your environment each time. Check the connection with `claude mcp list`.

### HTTPS certificate

MCP clients verify Frigate's certificate. The self-signed certificate Frigate generates by default is not trusted and does not name your host, so connections fail with a certificate error. Give Frigate a trusted certificate for the address the agent uses, either [with Let's Encrypt](../configuration/tls.md) or by putting Frigate behind a [reverse proxy](../guides/reverse_proxy.md) that has one.

## Tools

| Tool | Access | What it does |
| --- | --- | --- |
| `get_frigate_context` | read | Server time and timezone, camera and zone IDs, and how to pick search filters. Agents are told to call it first. |
| `search_objects` | read | Search past detections by camera, label, name, zone and time. With semantic search on, also by description ("person with a red umbrella"). |
| `find_similar_objects` | read | Find detections that look like a given one. Needs semantic search. |
| `get_categorized_object_names` | read | Known faces, license plates, classification names and delivery logos. |
| `get_live_context` | read | What a camera sees right now, with the current frame as an image. |
| `get_event_image` | read | Snapshot or thumbnail of a past detection. |
| `get_recap` | read | All alerts and detections in a time range, for summaries. |
| `get_profile_status` | read | The active profile and when each profile was last used ("what happened while I was away"). |
| `get_export_cases` | read | Export cases and how many clips each holds. |
| `set_camera_state` | admin | Turn detection, recording, snapshots, notifications and other features on or off, or switch profiles. |
| `start_camera_watch` / `stop_camera_watch` | admin | Watch a camera and send a notification when a condition is met. Needs a GenAI provider with vision. |
| `create_export` | admin | Save a clip of a camera's recording. |

## Protocol details

The endpoint implements the MCP Streamable HTTP transport and answers every request with a single JSON response. It does not open a server-sent events stream, keep sessions, or send requests to the client. It negotiates protocol versions `2024-11-05` through `2025-11-25`.
