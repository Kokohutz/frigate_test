import { useCallback, useEffect, useMemo, useState } from "react";
import useSWR, { mutate } from "swr";
import axios from "axios";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { LuCopy, LuKeyRound, LuTriangleAlert } from "react-icons/lu";
import SettingsPage, {
  SettingsGroup,
} from "@/components/settings/SettingsPage";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { FrigateConfig } from "@/types/frigateConfig";
import { User } from "@/types/user";
import { baseUrl } from "@/api/baseUrl";

const LIFETIMES = [7, 30, 90, 180, 365];

type CreatedToken = {
  token: string;
  username: string;
  role: string;
  expires_at: number;
};

function copyText(text: string, done: string) {
  if (!navigator.clipboard) {
    return false;
  }
  navigator.clipboard
    .writeText(text)
    .then(() => toast.success(done, { position: "top-center" }))
    .catch(() => undefined);
  return true;
}

function CodeBlock({ code, label }: { code: string; label: string }) {
  const { t } = useTranslation(["views/settings"]);
  return (
    <div className="relative">
      <pre
        aria-label={label}
        className="scrollbar-container max-h-80 overflow-auto rounded-md bg-secondary p-3 pr-12 font-mono text-xs leading-relaxed"
      >
        {code}
      </pre>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        className="absolute right-1 top-1"
        aria-label={t("mcp.copy")}
        onClick={() => copyText(code, t("mcp.copied"))}
      >
        <LuCopy className="size-4" />
      </Button>
    </div>
  );
}

export default function McpServerView() {
  const { t } = useTranslation(["views/settings"]);

  useEffect(() => {
    document.title = t("documentTitle.mcpServer");
  }, [t]);

  const { data: config } = useSWR<FrigateConfig>("config");
  const { data: users } = useSWR<User[]>("users");
  const enabled = config?.mcp?.enabled ?? false;
  const maxDays = config?.mcp?.max_token_days ?? 90;
  const lifetimes = useMemo(
    () => LIFETIMES.filter((days) => days <= maxDays),
    [maxDays],
  );

  const [saving, setSaving] = useState(false);
  const [username, setUsername] = useState<string>("");
  const [days, setDays] = useState<string>("30");
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<CreatedToken | null>(null);

  const endpoint = `${baseUrl}api/mcp`;

  useEffect(() => {
    if (!lifetimes.includes(Number(days)) && lifetimes.length) {
      setDays(String(lifetimes[lifetimes.length - 1]));
    }
  }, [lifetimes, days]);

  const selectedUser = users?.find((u) => u.username === username);

  const toggle = useCallback(
    async (next: boolean) => {
      setSaving(true);
      try {
        const res = await axios.put("config/set", {
          config_data: { mcp: { enabled: next } },
          requires_restart: 0,
        });
        if (res.data?.success) {
          await mutate("config");
          if (!next) {
            setCreated(null);
          }
          toast.success(
            next ? t("mcp.toast.enabled") : t("mcp.toast.disabled"),
            { position: "top-center" },
          );
        } else {
          toast.error(res.data?.message ?? t("mcp.toast.error"), {
            position: "top-center",
          });
        }
      } catch (e: unknown) {
        const msg =
          axios.isAxiosError(e) && e.response?.data?.message
            ? e.response.data.message
            : t("mcp.toast.error");
        toast.error(msg, { position: "top-center" });
      } finally {
        setSaving(false);
      }
    },
    [t],
  );

  const createToken = useCallback(async () => {
    if (!username) {
      return;
    }
    setCreating(true);
    try {
      const res = await axios.post("mcp/token", {
        username,
        days: Number(days),
      });
      if (res.data?.success) {
        setCreated(res.data as CreatedToken);
      } else {
        toast.error(res.data?.message ?? t("mcp.toast.tokenError"), {
          position: "top-center",
        });
      }
    } catch (e: unknown) {
      const msg =
        axios.isAxiosError(e) && e.response?.data?.message
          ? e.response.data.message
          : t("mcp.toast.tokenError");
      toast.error(msg, { position: "top-center" });
    } finally {
      setCreating(false);
    }
  }, [username, days, t]);

  const snippets = useMemo(
    () => ({
      python: `import asyncio, os
from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

options = ClaudeAgentOptions(
    mcp_servers={
        "frigate": {
            "type": "http",
            "url": "${endpoint}",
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

asyncio.run(main())`,
      typescript: `import { query } from "@anthropic-ai/claude-agent-sdk";

for await (const message of query({
  prompt: "What happened at the front door today?",
  options: {
    mcpServers: {
      frigate: {
        type: "http",
        url: "${endpoint}",
        headers: { Authorization: \`Bearer \${process.env.FRIGATE_MCP_TOKEN}\` },
      },
    },
    // auto-approve every Frigate tool this token can use
    allowedTools: ["mcp__frigate"],
  },
})) {
  if (message.type === "result" && message.subtype === "success") {
    console.log(message.result);
  }
}`,
      claudeCode: `# the token stays in your environment; the config only stores the reference
claude mcp add-json frigate '{"type":"http","url":"${endpoint}","headers":{"Authorization":"Bearer \${FRIGATE_MCP_TOKEN}"}}'`,
    }),
    [endpoint],
  );

  return (
    <SettingsPage title={t("mcp.title")} description={t("mcp.desc")}>
      <SettingsGroup>
        <div className="flex items-center justify-between gap-4">
          <div className="flex flex-col gap-1">
            <Label
              htmlFor="mcp-toggle"
              className="cursor-pointer text-sm font-medium"
            >
              {t("mcp.toggle")}
            </Label>
            <p className="text-sm text-muted-foreground">
              {t("mcp.toggleDesc")}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {saving && <ActivityIndicator className="size-4" />}
            <Switch
              id="mcp-toggle"
              checked={enabled}
              disabled={saving || !config}
              onCheckedChange={toggle}
            />
          </div>
        </div>
        {enabled && (
          <div className="mt-4 space-y-1 border-t border-border pt-4">
            <Label className="text-xs text-muted-foreground">
              {t("mcp.endpoint")}
            </Label>
            <div className="flex items-center gap-2">
              <code className="min-w-0 flex-1 truncate rounded bg-secondary px-2 py-1 text-xs">
                {endpoint}
              </code>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                aria-label={t("mcp.copy")}
                onClick={() => copyText(endpoint, t("mcp.copied"))}
              >
                <LuCopy className="size-4" />
              </Button>
            </div>
          </div>
        )}
      </SettingsGroup>

      {enabled && (
        <SettingsGroup
          title={t("mcp.tokens.title")}
          description={t("mcp.tokens.desc")}
        >
          <div className="grid gap-4 md:grid-cols-[1fr_12rem_auto] md:items-end">
            <div className="space-y-1.5">
              <Label htmlFor="mcp-user">{t("mcp.tokens.user")}</Label>
              <Select value={username} onValueChange={setUsername}>
                <SelectTrigger id="mcp-user">
                  <SelectValue placeholder={t("mcp.tokens.userPlaceholder")} />
                </SelectTrigger>
                <SelectContent>
                  {(users ?? []).map((user) => (
                    <SelectItem key={user.username} value={user.username}>
                      {user.username} · {user.role}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="mcp-days">{t("mcp.tokens.lifetime")}</Label>
              <Select value={days} onValueChange={setDays}>
                <SelectTrigger id="mcp-days">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {lifetimes.map((value) => (
                    <SelectItem key={value} value={String(value)}>
                      {t("mcp.tokens.days", { count: value })}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <Button
              variant="select"
              disabled={!username || creating}
              onClick={createToken}
              className="gap-2"
            >
              {creating ? (
                <ActivityIndicator className="size-4" />
              ) : (
                <LuKeyRound className="size-4" />
              )}
              {t("mcp.tokens.create")}
            </Button>
          </div>

          {selectedUser?.role === "admin" && (
            <p className="mt-3 flex items-start gap-2 text-sm text-amber-700 dark:text-amber-400">
              <LuTriangleAlert className="mt-0.5 size-4 shrink-0" />
              {t("mcp.tokens.adminWarning")}
            </p>
          )}

          {created && (
            <div
              role="status"
              className="mt-4 space-y-2 rounded-md border border-border bg-background p-3"
            >
              <p className="text-sm font-medium">
                {t("mcp.tokens.createdTitle", {
                  user: created.username,
                  date: new Date(created.expires_at * 1000).toLocaleDateString(
                    undefined,
                    { dateStyle: "medium" },
                  ),
                })}
              </p>
              <p className="text-sm text-muted-foreground">
                {t("mcp.tokens.createdDesc")}
              </p>
              <CodeBlock
                code={`export FRIGATE_MCP_TOKEN=${created.token}`}
                label={t("mcp.tokens.tokenLabel")}
              />
            </div>
          )}

          <p className="mt-4 text-sm text-muted-foreground">
            {t("mcp.tokens.revoke")}
          </p>
        </SettingsGroup>
      )}

      {enabled && (
        <SettingsGroup
          title={t("mcp.connect.title")}
          description={t("mcp.connect.desc")}
        >
          <Tabs defaultValue="python">
            <TabsList className="h-auto flex-wrap justify-start">
              <TabsTrigger value="python">
                {t("mcp.connect.python")}
              </TabsTrigger>
              <TabsTrigger value="typescript">
                {t("mcp.connect.typescript")}
              </TabsTrigger>
              <TabsTrigger value="claudeCode">
                {t("mcp.connect.claudeCode")}
              </TabsTrigger>
            </TabsList>
            <TabsContent value="python" className="mt-3">
              <CodeBlock
                code={snippets.python}
                label={t("mcp.connect.python")}
              />
            </TabsContent>
            <TabsContent value="typescript" className="mt-3">
              <CodeBlock
                code={snippets.typescript}
                label={t("mcp.connect.typescript")}
              />
            </TabsContent>
            <TabsContent value="claudeCode" className="mt-3">
              <CodeBlock
                code={snippets.claudeCode}
                label={t("mcp.connect.claudeCode")}
              />
            </TabsContent>
          </Tabs>
          <p className="mt-3 text-sm text-muted-foreground">
            {t("mcp.connect.tls")}
          </p>
        </SettingsGroup>
      )}
    </SettingsPage>
  );
}
