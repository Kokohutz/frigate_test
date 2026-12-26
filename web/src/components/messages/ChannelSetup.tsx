import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { CheckResult } from "@/components/config-form/theme/widgets/CheckResult";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import type { Messages } from "@/hooks/use-messages";
import type { RuleText } from "@/hooks/use-rule-text";
import {
  completeSettings,
  isComplete,
  readSettings,
  writeSettings,
} from "@/lib/messages/channels";
import type { MessengerChannel, TestAnswer } from "@/types/messages";
import { getErrorMessage } from "@/utils/errorUtil";
import ChannelFields from "./ChannelFields";

type ChannelSetupProps = {
  channel: MessengerChannel;
  messages: Messages;
  text: RuleText;
  /** It's set up, or taken away. */
  onDone: () => void;
  onCancel: () => void;
};

/** How to reach a messenger, which can be tried before it's saved. */
export default function ChannelSetup({
  channel,
  messages: { settings, status, save, removeChannel, test },
  text,
  onDone,
  onCancel,
}: ChannelSetupProps) {
  const { t } = useTranslation(["views/messages", "common"]);
  const [values, setValues] = useState(() =>
    readSettings(settings?.channels[channel]),
  );
  const [answer, setAnswer] = useState<TestAnswer | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const isSaved = status?.channels[channel].is_ready ?? false;
  const name = text.channelText(channel);

  /** Do something that takes a moment, and tell if it goes wrong. */
  const run = async (action: () => Promise<void>) => {
    setIsBusy(true);

    try {
      await action();
    } catch (error) {
      toast.error(t("saveFailed", { error: getErrorMessage(error) }));
    } finally {
      setIsBusy(false);
    }
  };

  const store = async () => {
    await save({ channels: { [channel]: writeSettings(channel, values) } });
    onDone();
  };

  const tryOut = async () => {
    setAnswer(null);
    const answer = await test(channel, completeSettings(channel, values));

    if (answer.success) {
      await store();
      toast.success(t("channels.works", { channel: name }));
    } else {
      setAnswer(answer);
    }
  };

  const remove = async () => {
    const left = await removeChannel(channel);

    if (isComplete(channel, readSettings(left?.channels[channel]))) {
      // the service that did this before had them, and they still count
      toast.error(t("channels.stillSet"), { duration: 10_000 });
    } else {
      onDone();
    }
  };

  return (
    <form
      className="flex max-w-2xl flex-col gap-5"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        run(tryOut);
      }}
    >
      <ChannelFields
        channel={channel}
        values={values}
        onChange={(changes) => {
          // says nothing about others
          setAnswer(null);
          setValues((values) => ({ ...values, ...changes }));
        }}
        text={text}
      />
      <div role="status" className="empty:hidden">
        {answer && !answer.success && (
          <CheckResult isGood={false} details={answer.detail}>
            {text.troubleText(channel, answer.trouble)}
          </CheckResult>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="submit"
          variant="select"
          size="sm"
          disabled={isBusy || !isComplete(channel, values)}
        >
          {isBusy ? t("channels.testing") : t("channels.testAndSave")}
        </Button>
        {answer && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isBusy}
            onClick={() => run(store)}
          >
            {t("channels.saveAnyway")}
          </Button>
        )}
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={isBusy}
          onClick={onCancel}
        >
          {t("button.cancel", { ns: "common" })}
        </Button>
        {isSaved && (
          <RemoveButton
            name={name}
            disabled={isBusy}
            onRemove={() => run(remove)}
          />
        )}
      </div>
    </form>
  );
}

type RemoveButtonProps = {
  name: string;
  disabled: boolean;
  onRemove: () => void;
};

/** Asks first, as nobody can bring the secrets back. */
function RemoveButton({ name, disabled, onRemove }: RemoveButtonProps) {
  const { t } = useTranslation(["views/messages", "common"]);

  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button
          type="button"
          className="text-danger hover:text-danger sm:ml-auto"
          variant="ghost"
          size="sm"
          disabled={disabled}
        >
          {t("channels.remove")}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {t("channels.removeTitle", { channel: name })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {t("channels.removeDesc")}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>
            {t("button.cancel", { ns: "common" })}
          </AlertDialogCancel>
          <AlertDialogAction
            className={buttonVariants({ variant: "destructive" })}
            onClick={onRemove}
          >
            {t("channels.remove")}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
