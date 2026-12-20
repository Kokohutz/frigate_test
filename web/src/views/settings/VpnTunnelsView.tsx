import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import SettingsPage from "@/components/settings/SettingsPage";
import VpnTunnelsManager from "@/components/settings/vpn/VpnTunnelsManager";

export default function VpnTunnelsView() {
  const { t } = useTranslation(["views/settings"]);

  useEffect(() => {
    document.title = t("documentTitle.vpnTunnels");
  }, [t]);

  return (
    <SettingsPage title={t("vpn.title")} description={t("vpn.description")}>
      <div className="max-w-3xl">
        <VpnTunnelsManager showDescription={false} />
      </div>
    </SettingsPage>
  );
}
