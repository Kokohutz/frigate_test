import { useMemo } from "react";
import type { IconType } from "react-icons";
import {
  LuBellRing,
  LuBlocks,
  LuBot,
  LuClockAlert,
  LuCloud,
  LuCpu,
  LuHardDrive,
  LuHouse,
  LuFolderInput,
  LuGauge,
  LuGlobeLock,
  LuLayers,
  LuLibrary,
  LuMonitorPlay,
  LuPackage,
  LuSearch,
  LuRectangleEllipsis,
  LuRoute,
  LuScanEye,
  LuShieldCheck,
  LuSparkles,
  LuUsers,
  LuVolume2,
  LuWaypoints,
  LuZoomIn,
} from "react-icons/lu";
import { useTranslation } from "react-i18next";
import { guides, type GuideSlug } from "@/lib/guides/guides";

export type Guide = {
  slug: GuideSlug;
  /** Where it is in the documentation. */
  page: string;
  title: string;
  description: string;
  Icon: IconType;
};

/** The guides that are part of the app, with their names in the user's language. */
export function useGuides(): Guide[] {
  const { t } = useTranslation(["views/guides"]);

  return useMemo(
    () =>
      guides.map(({ slug, page }) => {
        switch (slug) {
          case "camera-blocks":
            return {
              slug,
              page,
              title: t("guide.cameraBlocks.title"),
              description: t("guide.cameraBlocks.description"),
              Icon: LuBlocks,
            };
          case "auto-view":
            return {
              slug,
              page,
              title: t("guide.autoView.title"),
              description: t("guide.autoView.description"),
              Icon: LuMonitorPlay,
            };
          case "zoom":
            return {
              slug,
              page,
              title: t("guide.zoom.title"),
              description: t("guide.zoom.description"),
              Icon: LuZoomIn,
            };
          case "people":
            return {
              slug,
              page,
              title: t("guide.people.title"),
              description: t("guide.people.description"),
              Icon: LuUsers,
            };
          case "plates":
            return {
              slug,
              page,
              title: t("guide.plates.title"),
              description: t("guide.plates.description"),
              Icon: LuRectangleEllipsis,
            };
          case "packages":
            return {
              slug,
              page,
              title: t("guide.packages.title"),
              description: t("guide.packages.description"),
              Icon: LuPackage,
            };
          case "search":
            return {
              slug,
              page,
              title: t("guide.search.title"),
              description: t("guide.search.description"),
              Icon: LuSearch,
            };
          case "paths":
            return {
              slug,
              page,
              title: t("guide.paths.title"),
              description: t("guide.paths.description"),
              Icon: LuRoute,
            };
          case "sounds":
            return {
              slug,
              page,
              title: t("guide.sounds.title"),
              description: t("guide.sounds.description"),
              Icon: LuVolume2,
            };
          case "unusual":
            return {
              slug,
              page,
              title: t("guide.unusual.title"),
              description: t("guide.unusual.description"),
              Icon: LuClockAlert,
            };
          case "messages":
            return {
              slug,
              page,
              title: t("guide.messages.title"),
              description: t("guide.messages.description"),
              Icon: LuBellRing,
            };
          case "local-mode":
            return {
              slug,
              page,
              title: t("guide.localMode.title"),
              description: t("guide.localMode.description"),
              Icon: LuGlobeLock,
            };
          case "viewing-devices":
            return {
              slug,
              page,
              title: t("guide.viewingDevices.title"),
              description: t("guide.viewingDevices.description"),
              Icon: LuScanEye,
            };
          case "smooth-motion":
            return {
              slug,
              page,
              title: t("guide.smoothMotion.title"),
              description: t("guide.smoothMotion.description"),
              Icon: LuGauge,
            };
          case "storage-location":
            return {
              slug,
              page,
              title: t("guide.storageLocation.title"),
              description: t("guide.storageLocation.description"),
              Icon: LuFolderInput,
            };
          case "modal":
            return {
              slug,
              page,
              title: t("guide.modal.title"),
              description: t("guide.modal.description"),
              Icon: LuCloud,
            };
          case "model-library":
            return {
              slug,
              page,
              title: t("guide.modelLibrary.title"),
              description: t("guide.modelLibrary.description"),
              Icon: LuLibrary,
            };
          case "cpu-saver":
            return {
              slug,
              page,
              title: t("guide.cpuSaver.title"),
              description: t("guide.cpuSaver.description"),
              Icon: LuCpu,
            };
          case "second-disk":
            return {
              slug,
              page,
              title: t("guide.secondDisk.title"),
              description: t("guide.secondDisk.description"),
              Icon: LuHardDrive,
            };
          case "vpn":
            return {
              slug,
              page,
              title: t("guide.vpn.title"),
              description: t("guide.vpn.description"),
              Icon: LuShieldCheck,
            };
          case "assistants":
            return {
              slug,
              page,
              title: t("guide.assistants.title"),
              description: t("guide.assistants.description"),
              Icon: LuSparkles,
            };
          case "home-assistant":
            return {
              slug,
              page,
              title: t("guide.homeAssistant.title"),
              description: t("guide.homeAssistant.description"),
              Icon: LuHouse,
            };
          case "ai-providers":
            return {
              slug,
              page,
              title: t("guide.aiProviders.title"),
              description: t("guide.aiProviders.description"),
              Icon: LuWaypoints,
            };
          case "account-pools":
            return {
              slug,
              page,
              title: t("guide.accountPools.title"),
              description: t("guide.accountPools.description"),
              Icon: LuLayers,
            };
          case "ai-agents":
            return {
              slug,
              page,
              title: t("guide.aiAgents.title"),
              description: t("guide.aiAgents.description"),
              Icon: LuBot,
            };
        }
      }),
    [t],
  );
}
