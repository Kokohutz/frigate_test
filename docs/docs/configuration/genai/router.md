---
id: genai_router
title: Account pools (router)
---

import NavPath from "@site/src/components/NavPath";

A router pool lists several model accounts or endpoints under one GenAI entry. Each request goes to an account that still has room under its limits. When an account is rate limited, unreachable or out of its daily allowance, Frigate skips it and uses the next one.

Use a pool to:

- Try a model on your own hardware first and fall back to a cloud account when that machine is off or busy
- Spread work over several machines, such as a desktop and a laptop, each running Ollama or llama.cpp
- Keep a paid account as the last resort, used only once the cheaper accounts are used up for the day

The pool takes roles like any other provider, so review descriptions, object descriptions, chat and the [assistants](/integrations/assistants) all use it without other changes.

:::warning Respect each provider's terms

Many providers allow one free account per person and forbid creating extra accounts to get past their free limits. A pool is for combining your own machines, different providers and accounts you are entitled to, not for stacking free accounts on one provider.

:::

## Configuration

```yaml
genai:
  pool:
    provider: router
    roles:
      - descriptions
      - chat
    router:
      strategy: priority # priority, round_robin or least_used
      cooldown_seconds: 60
      max_attempts: 3
      accounts:
        # tried first: the desktop in the office
        - name: desktop
          provider: ollama
          base_url: http://192.168.1.20:11434
          model: qwen2.5vl:7b
        # then the laptop, when it is on
        - name: laptop
          provider: ollama
          base_url: http://192.168.1.31:11434
          model: qwen2.5vl:3b
        # then a cloud account, within its free allowance
        - name: gemini
          provider: gemini
          api_key: "{FRIGATE_GEMINI_API_KEY}"
          model: gemini-2.5-flash
          limits:
            requests_per_minute: 10
            requests_per_day: 250
        # last resort, paid
        - name: openai
          provider: openai
          api_key: "{FRIGATE_OPENAI_API_KEY}"
          model: gpt-4o-mini
          limits:
            requests_per_day: 500
```

Each account takes the same settings as a single provider (`provider`, `api_key`, `base_url`, `model`, `provider_options`, `runtime_options`), plus:

| Setting | Meaning |
| --- | --- |
| `name` | Label in the status view and logs. Defaults to the provider and a number, such as `ollama-1`. |
| `enabled` | Set to `false` to stop using an account without removing it. |
| `limits.requests_per_minute` | Most requests in any 60 seconds. |
| `limits.requests_per_day` | Most requests per day. The count resets at midnight UTC. |

Keep keys in environment variables, as above, rather than in the config file. The settings page and `/api/config` never show them.

## Picking an account

| Strategy | Picks |
| --- | --- |
| `priority` (default) | The first account in the list with room left. Put local and free accounts first. |
| `round_robin` | Each account in turn. |
| `least_used` | The account that has used the smallest share of its daily limit. |

An account is skipped while it is turned off, at a limit, or cooling down after a failure. A failed request moves on to the next account, up to `max_attempts` accounts per request. The first failure benches an account for `cooldown_seconds`, and each further failure in a row doubles that time, up to an hour. One success clears it.

Requests that include images skip accounts whose model cannot read images.

Request counts are shared by every Frigate process and kept across restarts in `/config/.genai_router_usage.json`. The file holds counts only, never keys. The same account listed in two pools shares one set of counts.

### Embeddings

Vectors from different models cannot be compared, so semantic search would break if embeddings were spread over different models. With the `embeddings` role, a pool only uses accounts that run the same provider and model as its first enabled account. Other accounts in the pool still serve the pool's other roles.

## Checking usage

`GET /api/genai/router` (admin only) lists each pool's accounts with requests today and in the last minute, their limits, whether the router can use them now, and why not. Keys and endpoints are never included.

```json
{
  "pool": {
    "strategy": "priority",
    "roles": ["descriptions", "chat"],
    "accounts": [
      { "name": "desktop", "available": false, "reason": "cooling down after errors", "requests_today": 41 },
      { "name": "gemini", "available": true, "requests_today": 112, "requests_per_day": 250 }
    ]
  }
}
```

The account list can also be edited under <NavPath path="Settings > Enrichments > Generative AI" />. Hidden keys stay as saved unless you type a new one.
