import { type FormEvent, type ReactNode, useId, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { LuSearch } from "react-icons/lu";
import { toast } from "sonner";
import { CheckResult } from "@/components/config-form/theme/widgets/CheckResult";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import SecretInput from "@/components/input/SecretInput";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  findHomeAssistant,
  type HomeAssistant,
  testBroker,
} from "@/hooks/use-home-assistant";
import { getHomeAssistantLink, isOnlyNearby } from "@/lib/homeAssistant";
import type {
  BrokerLogin,
  BrokerResult,
  FoundBroker,
  FoundHomeAssistant,
} from "@/types/homeAssistant";
import { cn } from "@/lib/utils";
import { getErrorMessage } from "@/utils/errorUtil";
import { MqttSettingsHint } from "./Connection";
import OutsideLink from "./OutsideLink";

const USUAL_PORT = 1883;

type BrokerSetupProps = {
  home: HomeAssistant;
  onDone: () => void;
  /** Left out if there's nothing to go back to. */
  onCancel?: () => void;
};

/** Leads to the broker of Home Assistant, step by step. */
export default function BrokerSetup({
  home,
  onDone,
  onCancel,
}: BrokerSetupProps) {
  const { t } = useTranslation(["views/homeAssistant", "common"]);
  const id = useId();
  const mqtt = home.config?.mqtt;
  // one that Home Assistant can't reach is of no use here
  const isUseful = !!mqtt?.host && !isOnlyNearby(mqtt.host);
  const [host, setHost] = useState(isUseful ? mqtt.host : "");
  const [port, setPort] = useState(String(isUseful ? mqtt.port : USUAL_PORT));
  const [user, setUser] = useState((isUseful && mqtt.user) || "");
  const [password, setPassword] = useState((isUseful && mqtt.password) || "");
  const [busy, setBusy] = useState<"testing" | "saving" | null>(null);
  const [result, setResult] = useState<BrokerResult | null>(null);

  const login: BrokerLogin = {
    host: host.trim(),
    port: Number(port),
    user: user.trim() || null,
    password: (user.trim() && password) || null,
  };
  const isValid =
    login.host !== "" &&
    Number.isInteger(login.port) &&
    login.port >= 1 &&
    login.port <= 65535 &&
    (login.user === null) === (login.password === null);
  const broker = `${login.host}:${login.port}`;

  const change = (action: () => void) => {
    // says nothing about others
    setResult(null);
    action();
  };

  const store = async () => {
    setBusy("saving");
    // nobody sets this up to see nothing
    await home.put({
      mqtt: { enabled: true, ...login },
      home_assistant: { enabled: true },
    });
    onDone();
  };

  const run = async (action: () => Promise<void>) => {
    try {
      await action();
    } catch (error) {
      toast.error(t("saveFailed", { error: getErrorMessage(error) }), {
        position: "top-center",
      });
    } finally {
      setBusy(null);
    }
  };

  const connect = async () => {
    setBusy("testing");
    setResult(null);
    const result = await testBroker(login);

    if (result === "fine") {
      await store();
      toast.success(t("setup.done"), { position: "top-center" });
    } else {
      setResult(result);
    }
  };

  const take = (broker: FoundBroker) =>
    change(() => {
      setHost(broker.host);
      setPort(String(broker.port));
    });

  return (
    <form
      className="flex max-w-2xl flex-col gap-5"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        run(connect);
      }}
    >
      <ol className="flex list-decimal flex-col gap-5 pl-5 text-sm marker:text-muted-foreground">
        <Step text="setup.broker">
          <OutsideLink
            href={getHomeAssistantLink("supervisor_addon", {
              addon: "core_mosquitto",
            })}
          >
            {t("setup.openBroker")}
          </OutsideLink>
        </Step>
        <Step text="setup.login">
          <OutsideLink href={getHomeAssistantLink("users")}>
            {t("setup.openUsers")}
          </OutsideLink>
        </Step>
        <Step text="setup.enter">
          <Finder chosen={login.host} onChoose={take} />
          <div className="grid grid-cols-[minmax(0,1fr)_6rem] items-end gap-x-3 gap-y-4 pt-1 sm:grid-cols-[repeat(2,minmax(0,1fr))_6rem]">
            <Field
              id={`${id}-host`}
              label={t("setup.host")}
              className="sm:col-span-2"
            >
              <Input
                id={`${id}-host`}
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                placeholder="192.168.1.20"
                value={host}
                onChange={({ target }) => change(() => setHost(target.value))}
              />
            </Field>
            <Field id={`${id}-port`} label={t("setup.port")}>
              <Input
                id={`${id}-port`}
                inputMode="numeric"
                autoComplete="off"
                value={port}
                onChange={({ target }) => change(() => setPort(target.value))}
              />
            </Field>
            <Field
              id={`${id}-user`}
              label={t("setup.user")}
              className="col-span-2 sm:col-span-1"
            >
              <Input
                id={`${id}-user`}
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                placeholder="frigate"
                value={user}
                onChange={({ target }) => change(() => setUser(target.value))}
              />
            </Field>
            <Field
              id={`${id}-password`}
              label={t("setup.password")}
              className="col-span-2"
            >
              <SecretInput
                id={`${id}-password`}
                label={t("setup.password")}
                value={password}
                onChange={(password) => change(() => setPassword(password))}
              />
            </Field>
          </div>
        </Step>
      </ol>
      <div role="status" className="empty:hidden">
        {result && result !== "fine" && (
          <CheckResult isGood={false}>
            {t(`setup.result.${result}`, { broker })}
          </CheckResult>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="submit"
          variant="select"
          size="sm"
          disabled={busy !== null || !isValid}
        >
          {busy === "testing" ? t("setup.connecting") : t("setup.connect")}
        </Button>
        {result && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy !== null || !isValid}
            onClick={() => run(store)}
          >
            {t("setup.saveAnyway")}
          </Button>
        )}
        {onCancel && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy !== null}
            onClick={onCancel}
          >
            {t("button.cancel", { ns: "common" })}
          </Button>
        )}
      </div>
      <MqttSettingsHint />
    </form>
  );
}

type StepProps = {
  text: "setup.broker" | "setup.login" | "setup.enter";
  children: ReactNode;
};

function Step({ text, children }: StepProps) {
  return (
    <li className="pl-1">
      <div className="flex flex-col gap-3">
        <p className="text-pretty">
          <Trans ns="views/homeAssistant" i18nKey={text} />
        </p>
        {children}
      </div>
    </li>
  );
}

type FieldProps = {
  id: string;
  label: string;
  className?: string;
  children: ReactNode;
};

function Field({ id, label, className, children }: FieldProps) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  );
}

type FinderProps = { chosen: string; onChoose: (broker: FoundBroker) => void };

/** Looks for it, as hardly anybody knows its address by heart. */
function Finder({ chosen, onChoose }: FinderProps) {
  const { t } = useTranslation(["views/homeAssistant"]);
  const [isBusy, setIsBusy] = useState(false);
  const [found, setFound] = useState<FoundHomeAssistant | null>(null);

  const look = async () => {
    setIsBusy(true);
    setFound(null);

    try {
      const found = await findHomeAssistant();
      setFound(found);

      if (found.brokers.length === 1 && !chosen) {
        onChoose(found.brokers[0]);
      }
    } catch (error) {
      toast.error(t("setup.findFailed", { error: getErrorMessage(error) }), {
        position: "top-center",
      });
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <Button
        type="button"
        className="gap-2 self-start"
        variant="outline"
        size="sm"
        disabled={isBusy}
        onClick={look}
      >
        {isBusy ? (
          <ActivityIndicator className="size-4" />
        ) : (
          <LuSearch aria-hidden className="size-4" />
        )}
        {isBusy ? t("setup.finding") : t("setup.find")}
      </Button>
      <div role="status" className="flex flex-col gap-3 empty:hidden">
        {found && <Found {...{ found, chosen, onChoose }} />}
      </div>
    </div>
  );
}

function Found({
  found: { brokers, home_assistants: homes, networks },
  chosen,
  onChoose,
}: FinderProps & { found: FoundHomeAssistant }) {
  const { t, i18n } = useTranslation(["views/homeAssistant"]);

  if (brokers.length > 0) {
    return (
      <>
        <CheckResult isGood>{t("setup.foundBroker")}</CheckResult>
        <div className="flex flex-wrap gap-2">
          {brokers.map((broker) => {
            const { host, port } = broker;
            const name = port === USUAL_PORT ? host : `${host}:${port}`;
            return (
              <Button
                key={name}
                type="button"
                variant="outline"
                size="sm"
                aria-pressed={host === chosen}
                className="aria-pressed:border-selected aria-pressed:bg-selected/15"
                onClick={() => onChoose(broker)}
              >
                {t("setup.use", { host: name })}
              </Button>
            );
          })}
        </div>
      </>
    );
  }

  if (homes.length > 0) {
    return (
      <CheckResult isGood={false} details={homes.join(", ")}>
        {t("setup.foundHomeAssistant")}
      </CheckResult>
    );
  }

  return (
    <CheckResult isGood={false}>
      {networks.length > 0
        ? t("setup.nothing", {
            networks: new Intl.ListFormat(i18n.language).format(networks),
          })
        : t("setup.nothingAnywhere")}
    </CheckResult>
  );
}
