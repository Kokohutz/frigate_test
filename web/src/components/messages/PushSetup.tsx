import axios from "axios";
import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuCircleCheck } from "react-icons/lu";
import { toast } from "sonner";
import { mutate } from "swr";
import { CheckResult } from "@/components/config-form/theme/widgets/CheckResult";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { Messages } from "@/hooks/use-messages";
import {
  type PushObstacle,
  type PushState,
  usePushRegistration,
} from "@/hooks/use-push-registration";
import type { RuleText } from "@/hooks/use-rule-text";
import type { TestAnswer } from "@/types/messages";
import { getErrorMessage } from "@/utils/errorUtil";

type PushSetupProps = {
  messages: Messages;
  text: RuleText;
};

/** Gets messages on phones and computers that open Frigate in a browser. */
export default function PushSetup({ messages, text }: PushSetupProps) {
  const { t } = useTranslation(["views/messages"]);
  const { config, status, test } = messages;
  const { state, register, unregister } = usePushRegistration();
  const [answer, setAnswer] = useState<TestAnswer | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const isOn = state === "on";
  const devices = status?.devices ?? 0;

  /** Do something that takes a moment, and tell if it goes wrong. */
  const run = async (action: () => Promise<unknown>) => {
    setIsBusy(true);
    setAnswer(null);

    try {
      await action();
      await mutate("messages");
    } catch (error) {
      toast.error(t("push.failed", { error: getErrorMessage(error) }));
    } finally {
      setIsBusy(false);
    }
  };

  if (!config?.notifications.email && isPossible(state)) {
    return <EmailForm />;
  }

  return (
    <div className="flex max-w-2xl flex-col gap-4 text-sm">
      {isOn ? (
        <p className="flex items-start gap-2">
          <LuCircleCheck
            aria-hidden
            className="mt-0.5 size-4 shrink-0 text-success"
          />
          {t("push.on")}
        </p>
      ) : (
        <PushHint state={state} />
      )}
      {devices > 0 && (
        <p className="text-muted-foreground">
          {t("push.devices", { count: devices })}
        </p>
      )}
      <div role="status" className="empty:hidden">
        {answer && (
          <CheckResult
            isGood={answer.success}
            details={answer.success ? undefined : answer.detail}
          >
            {answer.success
              ? t("push.sent")
              : text.troubleText("push", answer.trouble)}
          </CheckResult>
        )}
      </div>
      <div className="flex flex-wrap gap-2">
        {(state === "off" || state === "unknown") && (
          <Button
            type="button"
            variant="select"
            size="sm"
            disabled={isBusy || state === "unknown"}
            onClick={() => run(register)}
          >
            {t("push.register")}
          </Button>
        )}
        {devices > 0 && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isBusy}
            onClick={() => run(async () => setAnswer(await test("push")))}
          >
            {t("push.test")}
          </Button>
        )}
        {isOn && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isBusy}
            onClick={() => run(unregister)}
          >
            {t("push.unregister")}
          </Button>
        )}
      </div>
    </div>
  );
}

/** Nobody should have to enter something first, only to read then that it can't work. */
function isPossible(state: PushState): boolean {
  return ["unknown", "off", "on"].includes(state);
}

/** What it's good for, or what's in the way. */
function PushHint({ state }: { state: PushObstacle | "off" | "unknown" }) {
  const { t } = useTranslation(["views/messages"]);

  switch (state) {
    case "off":
    case "unknown":
      return <p className="text-pretty">{t("push.off")}</p>;
    case "insecure":
      return <CheckResult isGood={false}>{t("push.insecure")}</CheckResult>;
    case "not_installed":
      return <CheckResult isGood={false}>{t("push.notInstalled")}</CheckResult>;
    case "unsupported":
      return <CheckResult isGood={false}>{t("push.unsupported")}</CheckResult>;
    case "blocked":
      return <CheckResult isGood={false}>{t("push.blocked")}</CheckResult>;
  }
}

/** The services of the browsers' makers want to be able to reach somebody. */
function EmailForm() {
  const { t } = useTranslation(["views/messages", "common"]);
  const id = useId();
  const [email, setEmail] = useState("");
  const [isBusy, setIsBusy] = useState(false);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setIsBusy(true);

    try {
      await axios.put("config/set", {
        requires_restart: 0,
        update_topic: "config/notifications",
        config_data: { notifications: { email: email.trim() } },
      });
      await mutate("config");
    } catch (error) {
      toast.error(t("saveFailed", { error: getErrorMessage(error) }));
      setIsBusy(false);
    }
  };

  return (
    <form className="flex max-w-2xl flex-col gap-3 text-sm" onSubmit={save}>
      <p className="text-pretty">{t("push.emailDesc")}</p>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={id}>{t("push.email")}</Label>
        <div className="flex gap-2">
          <Input
            id={id}
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <Button
            type="submit"
            className="h-10 shrink-0"
            variant="select"
            size="sm"
            disabled={isBusy || !email.trim()}
          >
            {t("button.continue", { ns: "common" })}
          </Button>
        </div>
      </div>
    </form>
  );
}
