import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { LuNetwork } from "react-icons/lu";
import Heading from "@/components/ui/heading";
import { Toaster } from "@/components/ui/sonner";
import VpnTunnelsManager from "@/components/settings/vpn/VpnTunnelsManager";

export default function VpnTunnelsView() {
  const { t } = useTranslation(["views/settings"]);

  useEffect(() => {
    document.title = t("documentTitle.vpnTunnels");
  }, [t]);

  return (
    <div className="flex h-full w-full flex-col gap-6 overflow-y-auto p-4 md:p-6">
      <Toaster position="top-center" />
      <Heading as="h3" className="flex items-center gap-2">
        <LuNetwork className="size-5" />
        {t("vpn.title")}
      </Heading>
      <div className="max-w-2xl">
        <VpnTunnelsManager />
      </div>
    </div>
  );
}
