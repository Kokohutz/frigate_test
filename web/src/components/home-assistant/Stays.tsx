import { useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import ToggleChips from "@/components/input/ToggleChips";
import Hint from "@/components/messages/Hint";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { getAttention, withOwn } from "@/lib/homeAssistant";
import type { FrigateConfig } from "@/types/frigateConfig";
import { useSecondsText } from "./use-seconds-text";

const USUAL = [10, 30, 60, 120, 300, 600];

type StaysProps = {
  config: FrigateConfig;
  /** After how many seconds somebody stays. */
  stays: number;
  /** The name of what turns on then. */
  example: string;
  onSave: (stays: number) => Promise<unknown>;
  /** Let Modal help while nobody watches. */
  onUseModal: () => Promise<unknown>;
};

/** Tells Home Assistant when somebody doesn't only pass by. */
export default function Stays({
  config,
  stays,
  example,
  onSave,
  onUseModal,
}: StaysProps) {
  const { t } = useTranslation(["views/homeAssistant"]);
  const secondsText = useSecondsText();
  const [isBusy, setIsBusy] = useState(false);

  const save = (stays: number) => {
    setIsBusy(true);
    onSave(stays).finally(() => setIsBusy(false));
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <Label asChild>
          <span>{t("stays.after")}</span>
        </Label>
        <ToggleChips
          label={t("stays.after")}
          options={withOwn(USUAL, stays).map((seconds) => ({
            value: String(seconds),
            text: secondsText(seconds),
          }))}
          chosen={[String(stays)]}
          onChange={([seconds]) => save(Number(seconds))}
          isSingle
          disabled={isBusy}
        />
        <p className="text-pretty text-sm text-muted-foreground">
          {t("stays.afterDesc", { name: example })}
        </p>
      </div>
      <AttentionHint config={config} onUseModal={onUseModal} />
    </div>
  );
}

type AttentionHintProps = Pick<StaysProps, "config" | "onUseModal">;

/** Nobody can tell how long somebody stays if nobody looks. */
function AttentionHint({ config, onUseModal }: AttentionHintProps) {
  const { t } = useTranslation(["views/homeAssistant"]);
  const [isBusy, setIsBusy] = useState(false);
  const attention = getAttention(config);

  switch (attention) {
    case "always":
      return null;
    case "modal":
      return <Hint>{t("stays.attention.modal")}</Hint>;
    case "watched":
      return <Hint isWarning>{t("stays.attention.watched")}</Hint>;
    case "needsModal":
      return (
        <Hint isWarning>
          <Trans
            ns="views/homeAssistant"
            i18nKey="stays.attention.needsModal"
            components={{
              settings: (
                <Link
                  className="underline underline-offset-2"
                  to="/settings?page=systemModal"
                />
              ),
            }}
          />
        </Hint>
      );
    case "couldUseModal":
      return (
        <div className="flex flex-col items-start gap-3">
          <Hint isWarning>{t("stays.attention.couldUseModal")}</Hint>
          <Button
            type="button"
            variant="select"
            size="sm"
            disabled={isBusy}
            onClick={() => {
              setIsBusy(true);
              onUseModal().finally(() => setIsBusy(false));
            }}
          >
            {t("stays.attention.useModal")}
          </Button>
        </div>
      );
  }
}
