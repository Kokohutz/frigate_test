import { useRef, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuBan, LuCircleCheck } from "react-icons/lu";
import { Link } from "react-router-dom";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import Hint from "@/components/messages/Hint";
import { Button } from "@/components/ui/button";
import type { HomeAssistant } from "@/hooks/use-home-assistant";
import { isOnlyNearby } from "@/lib/homeAssistant";
import type { HomeAssistantStatus } from "@/types/homeAssistant";
import BrokerSetup from "./BrokerSetup";

type ConnectionProps = { home: HomeAssistant };

/** Whether Frigate reaches the broker, and how to change that. */
export default function Connection({ home }: ConnectionProps) {
  const { t } = useTranslation(["views/homeAssistant"]);
  const { config, status } = home;
  const [isOpen, setIsOpen] = useState(false);
  const change = useRef<HTMLButtonElement | null>(null);

  if (!config?.mqtt.enabled) {
    return <BrokerSetup home={home} onDone={() => setIsOpen(false)} />;
  }

  const { host, port } = config.mqtt;
  const broker = port === 1883 ? host : `${host}:${port}`;

  if (isOpen) {
    const close = () => {
      setIsOpen(false);
      // what had the focus is gone then
      requestAnimationFrame(() => change.current?.focus());
    };

    return <BrokerSetup home={home} onDone={close} onCancel={close} />;
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 pt-1.5" role="status">
          {status ? (
            <State broker={broker} status={status} />
          ) : (
            <ActivityIndicator className="size-4" />
          )}
        </div>
        <Button
          ref={change}
          type="button"
          className="shrink-0"
          variant="outline"
          size="sm"
          onClick={() => setIsOpen(true)}
        >
          {t("connection.change")}
        </Button>
      </div>
      {status?.said_hello === null && isOnlyNearby(host) && (
        <Hint isWarning>{t("connection.nearby")}</Hint>
      )}
    </div>
  );
}

type StateProps = { broker: string; status: HomeAssistantStatus };

function State({ broker, status }: StateProps) {
  const { t } = useTranslation(["views/homeAssistant"]);
  const { state, problem } = status.broker;

  if (state === "paused") {
    return (
      <p className="flex items-start gap-2 text-sm">
        <LuBan
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400"
        />
        <span className="text-pretty [overflow-wrap:anywhere]">
          {t("connection.paused", { broker })}{" "}
          <Link
            className="whitespace-nowrap underline underline-offset-2"
            to="/settings?page=localMode"
          >
            {t("connection.openLocalMode")}
          </Link>
        </span>
      </p>
    );
  }

  if (state === "connected") {
    return (
      <p className="flex items-start gap-2 text-sm">
        <LuCircleCheck
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-success"
        />
        <span className="font-medium [overflow-wrap:anywhere]">
          {t("connection.connected", { broker })}
        </span>
      </p>
    );
  }

  if (problem) {
    return (
      <p className="flex items-start gap-2 text-sm">
        <FaTriangleExclamation
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-yellow-500"
        />
        <span className="text-pretty [overflow-wrap:anywhere]">
          {t(`connection.problem.${problem}`, { broker })}{" "}
          <span className="text-muted-foreground">
            {t("connection.retries")}
          </span>
        </span>
      </p>
    );
  }

  return (
    <p className="flex items-start gap-2 text-sm text-muted-foreground">
      <ActivityIndicator className="mt-0.5 size-4 shrink-0" />
      <span className="[overflow-wrap:anywhere]">
        {t("connection.connecting", { broker })}
      </span>
    </p>
  );
}

/** Leads to the settings that have everything. */
export function MqttSettingsHint() {
  return (
    <p className="text-pretty text-sm text-muted-foreground">
      <Trans
        ns="views/homeAssistant"
        i18nKey="setup.more"
        components={{
          settings: (
            <Link
              className="text-primary underline underline-offset-2"
              to="/settings?page=systemMqtt"
            />
          ),
        }}
      />
    </p>
  );
}
