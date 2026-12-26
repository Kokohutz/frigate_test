import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import SettingsRow from "@/components/settings/SettingsRow";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { getOwnTimezone, isSameTimezone } from "@/lib/messages/timezone";
import type { MessagesChanges } from "@/hooks/use-messages";
import type { MessagesConfig, MessagesStatus } from "@/types/messages";
import { ADDRESS_ID, getOwnAddress } from "./address";

type MoreSettingsProps = {
  settings: MessagesConfig;
  status?: MessagesStatus;
  /** Tells itself if it goes wrong. */
  onSave: (changes: MessagesChanges) => Promise<unknown>;
};

/** What all messages have in common. */
export default function MoreSettings({
  settings,
  status,
  onSave,
}: MoreSettingsProps) {
  return (
    <div className="flex flex-col gap-5">
      <Address
        // somebody else may have changed it
        key={settings.address}
        address={settings.address}
        onSave={(address) => onSave({ address })}
      />
      {status && (
        <Timezone
          timezone={status.timezone}
          onSave={(timezone) => onSave({ timezone })}
        />
      )}
    </div>
  );
}

type AddressProps = {
  address: string;
  onSave: (address: string) => Promise<unknown>;
};

/** Where the links in messages lead to. Only people know how they reach Frigate. */
function Address({ address, onSave }: AddressProps) {
  const { t } = useTranslation(["views/messages", "common"]);
  const [entered, setEntered] = useState(address);
  const [isBusy, setIsBusy] = useState(false);
  const own = getOwnAddress();

  const save = (event: FormEvent) => {
    event.preventDefault();
    setIsBusy(true);
    onSave(entered.trim()).finally(() => setIsBusy(false));
  };

  return (
    <form className="flex flex-col gap-2" onSubmit={save}>
      <div className="flex flex-col gap-1">
        <Label htmlFor={ADDRESS_ID} className="text-sm font-medium">
          {t("address.title")}
        </Label>
        <p
          id={`${ADDRESS_ID}-desc`}
          className="text-pretty text-sm text-muted-foreground"
        >
          {t("address.desc")}
        </p>
      </div>
      <div className="flex max-w-md gap-2">
        <Input
          id={ADDRESS_ID}
          type="url"
          autoComplete="off"
          aria-describedby={`${ADDRESS_ID}-desc`}
          placeholder={t("address.placeholder")}
          value={entered}
          onChange={(event) => setEntered(event.target.value)}
        />
        <Button
          type="submit"
          className="h-10 shrink-0"
          variant="outline"
          size="sm"
          disabled={isBusy || entered.trim() === address}
        >
          {t("button.save", { ns: "common" })}
        </Button>
      </div>
      {own && entered !== own && (
        <Button
          type="button"
          className="h-auto self-start whitespace-normal p-0 text-left [overflow-wrap:anywhere]"
          variant="link"
          size="sm"
          onClick={() => setEntered(own)}
        >
          {t("address.useThis", { address: own })}
        </Button>
      )}
    </form>
  );
}

type TimezoneProps = {
  timezone: string;
  onSave: (timezone: string) => Promise<unknown>;
};

/** Which clock the times of the rules are meant by. */
function Timezone({ timezone, onSave }: TimezoneProps) {
  const { t } = useTranslation(["views/messages"]);
  const [isBusy, setIsBusy] = useState(false);
  const own = getOwnTimezone();

  return (
    <SettingsRow
      label={t("timezone.title")}
      desc={t("timezone.desc", { timezone: timezone.replaceAll("_", " ") })}
      stack
    >
      {!isSameTimezone(own, timezone) && (
        <Button
          type="button"
          className="h-auto min-h-9 whitespace-normal text-left"
          variant="outline"
          size="sm"
          disabled={isBusy}
          onClick={() => {
            setIsBusy(true);
            onSave(own).finally(() => setIsBusy(false));
          }}
        >
          {t("timezone.useOwn", { timezone: own.replaceAll("_", " ") })}
        </Button>
      )}
    </SettingsRow>
  );
}
