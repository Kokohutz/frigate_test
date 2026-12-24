import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import SettingsPage from "@/components/settings/SettingsPage";
import VpnTunnelsManager from "@/components/settings/vpn/VpnTunnelsManager";
import { useDocDomain } from "@/hooks/use-doc-domain";

export default function VpnTunnelsView() {
  const { t } = useTranslation(["views/settings"]);
  const { getLocaleDocUrl } = useDocDomain();

  useEffect(() => {
    document.title = t("documentTitle.vpnTunnels");
  }, [t]);

  return (
    <SettingsPage
      title={t("vpn.title")}
      description={t("vpn.description")}
      docsUrl={getLocaleDocUrl("configuration/vpn")}
    >
      <div className="max-w-3xl">
        <VpnTunnelsManager showDescription={false} />
      </div>
    </SettingsPage>
  );
}
