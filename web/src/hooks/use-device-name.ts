import { isDesktop, isMobileOnly } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import { LuCloud, LuMonitor, LuSmartphone } from "react-icons/lu";
import {
  TbDeviceDesktopSearch,
  TbDeviceMobileSearch,
  TbDeviceTabletSearch,
} from "react-icons/tb";
import { DetectionDevice } from "@/lib/browser-detection/protocol";
import type { HelpingDevice } from "@/types/stats";

/** Fits the kind of device that this is. */
export const ThisDeviceIcon: IconType = isDesktop
  ? TbDeviceDesktopSearch
  : isMobileOnly
    ? TbDeviceMobileSearch
    : TbDeviceTabletSearch;

const PHONE_SYSTEMS = ["iOS", "Android"];

/** Fits the kind of a device that helps the server. */
export function getDeviceIcon(device?: HelpingDevice): IconType {
  return device?.is_rented
    ? LuCloud
    : device && PHONE_SYSTEMS.includes(device.system)
      ? LuSmartphone
      : LuMonitor;
}

/** What a device that helps the server is called, like "Chrome on Linux". */
export function useDeviceTitle(): (device: HelpingDevice) => string {
  const { t } = useTranslation(["views/system"]);

  return ({ is_rented, browser, system }) =>
    is_rented
      ? t("detection.now.rented")
      : browser && system
        ? t("detection.now.device", { browser, system })
        : t("detection.now.unknownDevice");
}

const KNOWN_VENDORS = ["apple", "nvidia", "amd", "intel", "qualcomm", "arm"];

/** What does the work on a device, like "Apple GPU". */
export function useDeviceName(): (
  device: Pick<DetectionDevice, "kind" | "vendor">,
) => string {
  const { t } = useTranslation(["views/live"]);

  return ({ kind, vendor }) =>
    kind === "cpu"
      ? t("deviceDetection.device.cpu")
      : vendor && KNOWN_VENDORS.includes(vendor)
        ? t(`deviceDetection.device.${vendor}`)
        : t("deviceDetection.device.gpu");
}
