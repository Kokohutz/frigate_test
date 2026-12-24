import { isDesktop, isMobileOnly } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import {
  TbDeviceDesktopSearch,
  TbDeviceMobileSearch,
  TbDeviceTabletSearch,
} from "react-icons/tb";
import { DetectionDevice } from "@/lib/browser-detection/protocol";

/** Fits the kind of device that this is. */
export const ThisDeviceIcon: IconType = isDesktop
  ? TbDeviceDesktopSearch
  : isMobileOnly
    ? TbDeviceMobileSearch
    : TbDeviceTabletSearch;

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
