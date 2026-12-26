import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { FrigateConfig } from "@/types/frigateConfig";

/** Says how long the clips that rules save stay, and what to do to keep one. */
export default function AutomaticClipsHint() {
  const { t, i18n } = useTranslation(["views/exports"]);
  const { data: config } = useSWR<FrigateConfig>("config");
  const isAdmin = useIsAdmin();

  if (!config?.assistants) {
    return null;
  }

  const { enabled, auto_clips: clips } = config.assistants;
  const isOn = enabled && clips.enabled;
  const size = clips.max_gb.toLocaleString(i18n.language);

  return (
    <p className="max-w-[75ch] text-sm text-muted-foreground">
      {!isOn
        ? t("automaticClips.off")
        : clips.keep_days == undefined
          ? t("automaticClips.limit", { size })
          : t("automaticClips.age", { size, count: clips.keep_days })}{" "}
      {isOn &&
        (isAdmin
          ? t("automaticClips.keepHint")
          : t("automaticClips.saveHint"))}{" "}
      {isAdmin && (
        <Link
          to="/settings?page=assistants"
          className="whitespace-nowrap text-primary underline underline-offset-2"
        >
          {t("automaticClips.settings")}
        </Link>
      )}
    </p>
  );
}
