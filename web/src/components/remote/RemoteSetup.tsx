import axios, { isAxiosError } from "axios";
import { FormEvent, ReactNode, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import {
  LuBookmark,
  LuCheck,
  LuMic,
  LuMove,
  LuVolume2,
  LuX,
  LuZoomIn,
} from "react-icons/lu";
import { toast } from "sonner";
import { useSWRConfig } from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  askCamera,
  CameraAbilities,
  CameraLogin,
  newAbilities,
  useCameraAbilities,
} from "@/hooks/use-camera-abilities";
import { cn } from "@/lib/utils";

type RemoteSetupProps = {
  camera: string;
  isOpen: boolean;
  onClose: () => void;
};

/** Shows what a camera can do besides sending video, and turns it on. */
export default function RemoteSetup({
  camera,
  isOpen,
  onClose,
}: RemoteSetupProps) {
  const { t } = useTranslation(["views/live", "common"]);
  const { data, error, mutate } = useCameraAbilities(camera, isOpen);
  const [login, setLogin] = useState<CameraLogin | null>(null);
  const [isAsking, setIsAsking] = useState(false);
  const isBusy = isAsking || (!data && !error);

  const ask = async (newLogin: CameraLogin | null) => {
    setIsAsking(true);

    try {
      await mutate(askCamera(camera, newLogin, true), { revalidate: false });
      setLogin(newLogin);
    } catch {
      // the message below tells
    } finally {
      setIsAsking(false);
    }
  };

  const askAgain = (
    <Button size="sm" onClick={() => void ask(login)}>
      {t("remote.setup.again")}
    </Button>
  );

  return (
    <Dialog open={isOpen} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="scrollbar-container max-h-[90dvh] max-w-md overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("remote.setup.title")}</DialogTitle>
          <DialogDescription>
            {data?.abilities
              ? t("remote.setup.model", {
                  model:
                    [data.abilities.make, data.abilities.model]
                      .filter(Boolean)
                      .join(" ") || t("remote.setup.thisCamera"),
                })
              : t("remote.setup.description")}
          </DialogDescription>
        </DialogHeader>
        {isBusy ? (
          <p
            className="flex items-center gap-3 py-6 text-sm text-primary-variant"
            role="status"
          >
            <ActivityIndicator size={20} />
            {t("remote.setup.asking")}
          </p>
        ) : !data ? (
          <Problem action={askAgain}>{t("remote.setup.failed")}</Problem>
        ) : (
          <>
            {data.state === "login" && (
              <LoginForm onSubmit={(newLogin) => void ask(newLogin)} />
            )}
            {data.state === "silent" && (
              <Problem action={askAgain}>
                {t(
                  data.make === "tplink" || data.talk === "tapo"
                    ? "remote.setup.silentTapo"
                    : "remote.setup.silent",
                )}
              </Problem>
            )}
            {data.state === "no_address" && (
              <Problem>{t("remote.setup.noAddress")}</Problem>
            )}
            {data.abilities && <AbilityList data={data} />}
            <SwitchOn
              key={String(newAbilities(data).move)}
              camera={camera}
              data={data}
              login={login}
              onDone={async () => {
                await mutate(askCamera(camera), { revalidate: false });
                onClose();
              }}
              onClose={onClose}
            />
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Problem({
  children,
  action,
}: {
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-start gap-3 text-sm text-primary-variant">
      <p className="text-pretty">{children}</p>
      {action}
    </div>
  );
}

function AbilityList({ data }: { data: CameraAbilities }) {
  const { t } = useTranslation(["views/live"]);
  const { abilities, talk } = data;

  if (!abilities) {
    return null;
  }

  const rows: [IconType, string, boolean][] = [
    [LuMove, t("remote.setup.turns"), abilities.turns],
    [LuZoomIn, t("remote.setup.zooms"), abilities.zooms],
    [
      LuBookmark,
      t("remote.setup.places", { count: abilities.presets }),
      abilities.presets > 0,
    ],
    [LuVolume2, t("remote.setup.speaker"), abilities.speaker || !!talk],
    [LuMic, t("remote.setup.microphone"), abilities.microphone],
  ];

  return (
    <ul className="grid grid-cols-1 gap-x-4 gap-y-2 text-sm min-[400px]:grid-cols-2">
      {rows.map(([Icon, name, hasIt]) => (
        <li
          key={name}
          className={cn(
            "flex items-center gap-2",
            hasIt ? "text-primary" : "text-muted-foreground",
          )}
        >
          <Icon className="size-4 shrink-0" />
          <span className="min-w-0 flex-1">{name}</span>
          {hasIt ? (
            <LuCheck
              className="size-4 shrink-0 text-success"
              aria-label={t("remote.setup.yes")}
            />
          ) : (
            <LuX
              className="size-4 shrink-0"
              aria-label={t("remote.setup.no")}
            />
          )}
        </li>
      ))}
    </ul>
  );
}

function LoginForm({ onSubmit }: { onSubmit: (login: CameraLogin) => void }) {
  const { t } = useTranslation(["views/live"]);
  const id = useId();
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");

  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSubmit({ user: user.trim(), password });
  };

  return (
    <form className="flex flex-col gap-3 text-sm" onSubmit={submit}>
      <p className="text-pretty text-primary-variant">
        {t("remote.setup.login")}
      </p>
      <Field id={`${id}-user`} label={t("remote.setup.user")}>
        <Input
          id={`${id}-user`}
          className="text-md"
          value={user}
          autoComplete="off"
          onChange={(event) => setUser(event.target.value)}
        />
      </Field>
      <Field id={`${id}-password`} label={t("remote.setup.password")}>
        <Input
          id={`${id}-password`}
          className="text-md"
          type="password"
          value={password}
          autoComplete="new-password"
          onChange={(event) => setPassword(event.target.value)}
        />
      </Field>
      <Button
        className="self-start"
        type="submit"
        variant="select"
        size="sm"
        disabled={!user.trim()}
      >
        {t("remote.setup.logIn")}
      </Button>
    </form>
  );
}

function Field({
  id,
  label,
  children,
}: {
  id: string;
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  );
}

type SwitchOnProps = {
  camera: string;
  data: CameraAbilities;
  login: CameraLogin | null;
  onDone: () => Promise<void>;
  onClose: () => void;
};

/** Lets somebody choose what to turn on, and does it. */
function SwitchOn({ camera, data, login, onDone, onClose }: SwitchOnProps) {
  const { t } = useTranslation(["views/live", "common"]);
  const { mutate } = useSWRConfig();
  const id = useId();
  const possible = newAbilities(data);
  const [move, setMove] = useState(true);
  const [talk, setTalk] = useState(true);
  const [appPassword, setAppPassword] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const needsApp = data.talk === "tapo";
  const wantsMove = possible.move && move;
  const wantsTalk = possible.talk && talk;
  const isReady =
    (wantsMove || wantsTalk) && !(wantsTalk && needsApp && !appPassword);

  if (!possible.move && !possible.talk) {
    const isInUse = data.can_move || data.can_talk;

    return (
      <>
        {data.state === "found" && (
          <p className="text-pretty text-sm text-primary-variant">
            {isInUse ? t("remote.setup.allOn") : t("remote.setup.nothing")}
            {isInUse &&
              data.can_talk &&
              !window.isSecureContext &&
              ` ${t("remote.setup.needsHttps")}`}
          </p>
        )}
        <DialogFooter>
          <Button size="sm" onClick={onClose}>
            {t("button.close", { ns: "common" })}
          </Button>
        </DialogFooter>
      </>
    );
  }

  const save = async () => {
    setIsSaving(true);

    try {
      const { data: answer } = await axios.post<{ needs_restart: boolean }>(
        `${camera}/remote/set_up`,
        {
          login,
          move: wantsMove,
          talk: wantsTalk,
          app_password: wantsTalk && needsApp ? appPassword : null,
        },
      );
      await Promise.all([
        mutate("config"),
        mutate(
          (key) => typeof key === "string" && key.startsWith("go2rtc/streams/"),
        ),
      ]);
      toast.success(
        answer.needs_restart
          ? t("remote.setup.restart")
          : t("remote.setup.saved"),
        { position: "top-center" },
      );
      await onDone();
    } catch (error) {
      const message = isAxiosError(error)
        ? (error.response?.data?.message ?? error.message)
        : String(error);
      toast.error(
        t("toast.save.error.title", { ns: "common", errorMessage: message }),
        { position: "top-center" },
      );
      setIsSaving(false);
    }
  };

  return (
    <>
      <div className="flex flex-col gap-4 border-t border-secondary-highlight pt-4 text-sm">
        {possible.move && (
          <Choice
            id={`${id}-move`}
            label={t("remote.setup.move")}
            description={t("remote.setup.moveDescription")}
            isOn={move}
            onChange={setMove}
          />
        )}
        {possible.talk && (
          <Choice
            id={`${id}-talk`}
            label={t("remote.setup.talk")}
            description={
              window.isSecureContext
                ? t("remote.setup.talkDescription")
                : t("remote.setup.needsHttps")
            }
            isOn={talk}
            onChange={setTalk}
          />
        )}
        {wantsTalk && needsApp && (
          <Field id={`${id}-app`} label={t("remote.setup.appPassword")}>
            <Input
              id={`${id}-app`}
              className="text-md"
              type="password"
              value={appPassword}
              autoComplete="new-password"
              aria-describedby={`${id}-app-hint`}
              onChange={(event) => setAppPassword(event.target.value)}
            />
            <p
              id={`${id}-app-hint`}
              className="text-pretty text-xs text-muted-foreground"
            >
              {t("remote.setup.appPasswordHint")}
            </p>
          </Field>
        )}
      </div>
      <DialogFooter className="gap-2 sm:space-x-0">
        <Button size="sm" onClick={onClose}>
          {t("button.cancel", { ns: "common" })}
        </Button>
        <Button
          size="sm"
          variant="select"
          disabled={!isReady || isSaving}
          onClick={() => void save()}
        >
          {isSaving && <ActivityIndicator className="mr-2" size={16} />}
          {t("remote.setup.turnOn")}
        </Button>
      </DialogFooter>
    </>
  );
}

type ChoiceProps = {
  id: string;
  label: string;
  description: string;
  isOn: boolean;
  onChange: (isOn: boolean) => void;
};

function Choice({ id, label, description, isOn, onChange }: ChoiceProps) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="flex flex-col gap-0.5">
        <Label htmlFor={id}>{label}</Label>
        <p
          id={`${id}-hint`}
          className="text-pretty text-xs text-muted-foreground"
        >
          {description}
        </p>
      </div>
      <Switch
        id={id}
        checked={isOn}
        aria-describedby={`${id}-hint`}
        onCheckedChange={onChange}
      />
    </div>
  );
}
