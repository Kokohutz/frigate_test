import { useState } from "react";
import { useTranslation } from "react-i18next";
import AddressForm from "@/components/input/AddressForm";
import SettingsRow from "@/components/settings/SettingsRow";
import { Button } from "@/components/ui/button";
import { getOwnTimezone, isSameTimezone } from "@/lib/messages/timezone";
import type { MessagesChanges } from "@/hooks/use-messages";
import type { MessagesConfig, MessagesStatus } from "@/types/messages";
import { ADDRESS_ID } from "./address";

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
  const { t } = useTranslation(["views/messages"]);

  return (
    <div className="flex flex-col gap-5">
      <AddressForm
        id={ADDRESS_ID}
        label={t("address.title")}
        desc={t("address.desc")}
        placeholder={t("address.placeholder")}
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
