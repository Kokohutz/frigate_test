import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { camerasOf } from "@/lib/messages/rules";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";
import type { SoundsState } from "@/types/sounds";
import Hint from "./Hint";

const LINK =
  "whitespace-nowrap rounded-sm text-primary underline underline-offset-2 outline-none focus-visible:ring-2 focus-visible:ring-selected";

type SoundHintProps = {
  rule: MessageRule;
  config: FrigateConfig;
  cameras: CameraConfig[];
};

/** What a message about a sound depends on. */
export default function SoundHint({ rule, config, cameras }: SoundHintProps) {
  const { t } = useTranslation(["views/messages"]);
  const { getLocaleDocUrl } = useDocDomain();
  const { data: state } = useSWR<SoundsState>("sounds", {
    revalidateOnFocus: false,
  });
  const chosen = camerasOf(rule, cameras).filter(({ enabled }) => enabled);

  if (
    state &&
    chosen.length > 0 &&
    chosen.every(({ name }) => state.microphones[name] === false)
  ) {
    return (
      <Hint isWarning>
        {t("sounds.silent", { count: chosen.length })}{" "}
        <a
          className={LINK}
          href={getLocaleDocUrl("usage/sounds#not-heard")}
          target="_blank"
          rel="noreferrer"
        >
          {t("sounds.help")}
        </a>
      </Hint>
    );
  }

  const doesServerListen = ({ audio }: CameraConfig) =>
    audio.enabled && rule.sounds.every((sound) => audio.listen.includes(sound));

  // it does that all the time if it's allowed to
  if (chosen.length > 0 && chosen.every(doesServerListen)) {
    return null;
  }

  if (config.modal?.enabled && config.modal.sounds && !config.local_mode) {
    return <Hint>{t("sounds.modal")}</Hint>;
  }

  return (
    <Hint>
      {t("sounds.nobody")}{" "}
      {!config.local_mode && (
        <Link className={LINK} to="/settings?page=systemModal" target="_blank">
          {t("sounds.useModal")}
        </Link>
      )}
    </Hint>
  );
}
