import axios from "axios";
import { useCallback, useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import { FrigateConfig } from "@/types/frigateConfig";
import { toast } from "sonner";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import Heading from "@/components/ui/heading";
import { Plus, Video } from "lucide-react";
import { LuTrash2 } from "react-icons/lu";
import { Toaster } from "@/components/ui/sonner";
import { cn } from "@/lib/utils";
import { getErrorMessage } from "@/utils/errorUtil";
import { useTranslation } from "react-i18next";

type FederatedInstance = {
  name: string;
  url: string;
  status: "online" | "offline" | "degraded" | string;
  cameras: number;
  events_today?: number;
  error?: string;
};

// Raw entry returned by GET /api/federation/instances: the remote instance's
// /api/stats payload (where `cameras` is an object keyed by camera name)
// plus `_url`, `_name`, `_healthy` and `_error` added by the hub.
type RawFederatedInstance = {
  _url?: string;
  _name?: string;
  _healthy?: boolean;
  _error?: string;
  cameras?: unknown;
};

function normalizeInstance(raw: RawFederatedInstance): FederatedInstance {
  const cameras =
    raw.cameras && typeof raw.cameras === "object"
      ? Object.keys(raw.cameras).length
      : 0;
  return {
    name: raw._name || raw._url || "",
    url: raw._url ?? "",
    status: raw._healthy ? "online" : "offline",
    cameras,
    error: raw._error,
  };
}

type AddInstanceForm = {
  name: string;
  url: string;
  token: string;
};

const EMPTY_FORM: AddInstanceForm = { name: "", url: "", token: "" };

function StatusDot({ status }: { status: string }) {
  const color =
    status === "online"
      ? "bg-green-500"
      : status === "degraded"
        ? "bg-yellow-500"
        : "bg-red-500";

  return (
    <span
      aria-hidden
      className={cn("inline-block size-2 rounded-full", color)}
    />
  );
}

type SavedInstance = { name: string; url: string };

/**
 * What's in the list right now, as somebody else may have changed it: entries are
 * only known by their place, as nobody gets to see their tokens.
 */
async function getSavedInstances(): Promise<SavedInstance[]> {
  const { data } = await axios.get("config");
  return data.federation?.instances ?? [];
}

function saveInstance(index: number, instance: object | null) {
  return axios.put("config/set", {
    requires_restart: 0,
    config_data: {
      federation: { enabled: true, instances: { [index]: instance } },
    },
  });
}

type AddInstanceDialogProps = {
  onClose: () => void;
  onAdded: () => void;
};

function AddInstanceDialog({ onClose, onAdded }: AddInstanceDialogProps) {
  const { t } = useTranslation(["views/federation"]);
  const [form, setForm] = useState<AddInstanceForm>({ ...EMPTY_FORM });
  const [saving, setSaving] = useState(false);

  const handleSave = useCallback(async () => {
    setSaving(true);
    try {
      const { length } = await getSavedInstances();
      await saveInstance(length, {
        name: form.name.trim(),
        url: form.url.trim(),
        ...(form.token && { token: form.token }),
      });
      onAdded();
      toast.success(t("toast.added", { name: form.name.trim() }), {
        position: "top-center",
      });
      onClose();
    } catch (error) {
      toast.error(t("toast.addFailed", { error: getErrorMessage(error) }), {
        position: "top-center",
      });
    } finally {
      setSaving(false);
    }
  }, [form, onAdded, onClose, t]);

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="sm:max-w-[440px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {t("dialog.title")}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-2">
          <div className="space-y-1.5">
            <Label htmlFor="inst-name">{t("dialog.name")}</Label>
            <Input
              id="inst-name"
              className="h-9"
              placeholder={t("dialog.namePlaceholder")}
              value={form.name}
              onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="inst-url">{t("dialog.url")}</Label>
            <Input
              id="inst-url"
              className="h-9"
              type="url"
              inputMode="url"
              placeholder="https://nvr.example.com"
              value={form.url}
              onChange={(e) => setForm((f) => ({ ...f, url: e.target.value }))}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="inst-token">{t("dialog.token")}</Label>
            <Input
              id="inst-token"
              type="password"
              className="h-9 font-mono text-xs"
              autoComplete="off"
              value={form.token}
              onChange={(e) =>
                setForm((f) => ({ ...f, token: e.target.value }))
              }
            />
          </div>
        </div>

        <DialogFooter className="gap-2">
          <Button variant="outline" className="flex-1" onClick={onClose}>
            {t("dialog.cancel")}
          </Button>
          <Button
            variant="select"
            className="flex-1"
            onClick={handleSave}
            disabled={saving || !form.name.trim() || !form.url.trim()}
          >
            {saving ? t("dialog.saving") : t("dialog.save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function FederatedDashboard() {
  const { t } = useTranslation(["views/federation"]);

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  const { data: config, mutate: mutateConfig } =
    useSWR<FrigateConfig>("config");
  const federation = (
    config as unknown as
      { federation?: { enabled?: boolean; instances?: unknown[] } } | undefined
  )?.federation;

  // The endpoint 404s while federation is disabled, so only ask once the
  // config says it is on.
  const {
    data: rawInstances,
    mutate,
    isLoading: instancesLoading,
  } = useSWR<RawFederatedInstance[]>(
    federation?.enabled ? "federation/instances" : null,
    {
      refreshInterval: 30_000,
      revalidateOnFocus: true,
    },
  );
  const isLoading = !config || instancesLoading;
  const instances = useMemo(
    () =>
      Array.isArray(rawInstances) ? rawInstances.map(normalizeInstance) : [],
    [rawInstances],
  );

  const [showAdd, setShowAdd] = useState(false);
  const [removed, setRemoved] = useState<FederatedInstance>();
  const [isAsking, setIsAsking] = useState(false);

  const onChanged = () => {
    mutate();
    mutateConfig();
  };

  const remove = async ({ name, url }: FederatedInstance) => {
    try {
      const saved = await getSavedInstances();
      const index = saved.findIndex(
        (instance) =>
          instance.url == url && (instance.name || instance.url) == name,
      );

      if (index >= 0) {
        await saveInstance(index, null);
      }

      toast.success(t("toast.removed", { name }), { position: "top-center" });
    } catch (error) {
      toast.error(t("toast.removeFailed", { error: getErrorMessage(error) }), {
        position: "top-center",
      });
    }

    onChanged();
  };

  return (
    <div className="flex size-full flex-col p-4">
      <Toaster position="top-center" />

      <div className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex flex-col gap-1">
          <Heading as="h3" className="mb-0">
            {t("title")}
          </Heading>
          <p className="text-sm text-muted-foreground">{t("desc")}</p>
        </div>
        {instances.length > 0 && (
          <Button
            className="flex items-center gap-2 self-start"
            onClick={() => setShowAdd(true)}
          >
            <Plus className="size-4" />
            {t("add")}
          </Button>
        )}
      </div>

      {isLoading ? (
        <div className="flex flex-1 items-center justify-center">
          <ActivityIndicator />
        </div>
      ) : instances.length > 0 ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {instances.map((inst, index) => (
            <InstanceCard
              key={`${index} ${inst.url}`}
              instance={inst}
              onRemove={() => {
                setRemoved(inst);
                setIsAsking(true);
              }}
            />
          ))}
        </div>
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 text-center">
          <Video className="size-10 text-muted-foreground" />
          <div>
            <p className="text-sm font-medium">{t("empty.title")}</p>
            <p className="mx-auto max-w-sm text-sm text-muted-foreground">
              {t("empty.desc")}
            </p>
          </div>
          <Button variant="default" onClick={() => setShowAdd(true)}>
            <Plus className="mr-2 size-4" />
            {t("empty.action")}
          </Button>
        </div>
      )}

      {showAdd && (
        <AddInstanceDialog
          onClose={() => setShowAdd(false)}
          onAdded={onChanged}
        />
      )}

      <AlertDialog open={isAsking} onOpenChange={setIsAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("remove.title", { name: removed?.name })}
            </AlertDialogTitle>
            <AlertDialogDescription>{t("remove.desc")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("dialog.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              className={buttonVariants({ variant: "destructive" })}
              onClick={() => removed && remove(removed)}
            >
              {t("remove.action")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

type InstanceCardProps = {
  instance: FederatedInstance;
  onRemove: () => void;
};

function InstanceCard({ instance, onRemove }: InstanceCardProps) {
  const { t } = useTranslation(["views/federation"]);
  const status = ["online", "offline", "degraded"].includes(instance.status)
    ? instance.status
    : "offline";

  return (
    <div className="flex flex-col gap-3 rounded-lg bg-background_alt p-4 md:rounded-2xl">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <a
            href={instance.url}
            target="_blank"
            rel="noopener noreferrer"
            className="block truncate font-medium hover:underline"
          >
            {instance.name}
          </a>
          <p className="truncate text-xs text-muted-foreground">
            {instance.url}
          </p>
        </div>
        <span
          className={cn(
            "inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium",
            status === "online" &&
              "bg-green-500/15 text-green-700 dark:text-green-400",
            status === "degraded" &&
              "bg-yellow-500/15 text-yellow-700 dark:text-yellow-400",
            status === "offline" &&
              "bg-red-500/15 text-red-700 dark:text-red-400",
          )}
        >
          <StatusDot status={status} />
          {t(`status.${status}`)}
        </span>
      </div>

      <div className="flex min-h-6 items-center justify-between gap-2 text-sm text-muted-foreground">
        {status !== "offline" && (
          <span className="flex items-center gap-1.5">
            <Video className="size-3.5" />
            {t("cameras", { count: instance.cameras })}
          </span>
        )}
        {status !== "online" && instance.error && (
          <span className="min-w-0 flex-1 break-words text-xs text-red-700 dark:text-red-400">
            {instance.error}
          </span>
        )}
        {typeof instance.events_today === "number" && (
          <span>{t("eventsToday", { count: instance.events_today })}</span>
        )}
        <Button
          variant="ghost"
          size="xs"
          className="-mr-1 ml-auto text-muted-foreground hover:text-primary"
          aria-label={t("remove.label", { name: instance.name })}
          onClick={onRemove}
        >
          <LuTrash2 className="size-4" />
        </Button>
      </div>
    </div>
  );
}
