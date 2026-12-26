import { useTranslation } from "react-i18next";
import { Trouble } from "@/components/pipeline/Station";
import { useBlockedDetectors } from "@/hooks/use-blocked-detectors";

/** Says which detectors get no pictures because of local mode. */
export function BlockedDetectors() {
  const { t } = useTranslation(["views/system"]);

  return useBlockedDetectors().map(({ id, params }) => (
    <Trouble
      key={id}
      action={{
        to: "/settings?page=localMode",
        text: t("detection.now.localMode"),
      }}
    >
      {t("health.notices.kinds.detector_blocked", params)}.
    </Trouble>
  ));
}
