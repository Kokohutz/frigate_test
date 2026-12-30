import { useTranslation } from "react-i18next";
import CopyableCode from "@/components/CopyableCode";
import { VpnMessageDetails } from "@/types/vpn";
import { isMissingInCompose } from "@/utils/vpnUtil";

const LINES = `cap_add:
  - NET_ADMIN
devices:
  - /dev/net/tun:/dev/net/tun`;

/** All that the container needs for tunnels, ready to copy. */
export default function VpnComposeHelp({
  reasons,
}: {
  reasons?: VpnMessageDetails[];
}) {
  const { t } = useTranslation(["views/settings"]);

  if (!isMissingInCompose(reasons)) {
    return null;
  }

  return (
    <div className="space-y-2">
      <p className="text-muted-foreground">{t("vpn.unsupported.compose")}</p>
      <CopyableCode code={LINES} label={t("vpn.unsupported.composeLabel")} />
    </div>
  );
}
