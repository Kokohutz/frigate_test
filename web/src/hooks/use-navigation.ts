import { ENV } from "@/env";
import { FrigateConfig } from "@/types/frigateConfig";
import { NavData } from "@/types/navigation";
import { useMemo } from "react";
import { isDesktop } from "react-device-detect";
import { FaCompactDisc, FaVideo } from "react-icons/fa";
import { IoSearch } from "react-icons/io5";
import { LuConstruction } from "react-icons/lu";
import {
  MdAccountTree,
  MdCategory,
  MdChat,
  MdVideoLibrary,
  MdDirectionsCar,
  MdHub,
  MdPeople,
  MdRoute,
} from "react-icons/md";
import { TbFaceId } from "react-icons/tb";
import useSWR from "swr";
import { useIsAdmin } from "./use-is-admin";

export const ID_LIVE = 1;
export const ID_REVIEW = 2;
export const ID_EXPLORE = 3;
export const ID_EXPORT = 4;
export const ID_PLAYGROUND = 5;
export const ID_FACE_LIBRARY = 6;
export const ID_CLASSIFICATION = 7;
export const ID_CHAT = 8;
export const ID_PIPELINE = 9;
export const ID_LICENSE_PLATES = 10;
export const ID_FEDERATION = 11;
export const ID_PATHS = 12;
export const ID_PEOPLE = 13;

export default function useNavigation(
  variant: "primary" | "secondary" = "primary",
) {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isAdmin = useIsAdmin();

  const hasChatAgent = useMemo(
    () =>
      Object.values(config?.genai ?? {}).some((agent) =>
        agent?.roles?.includes("chat"),
      ),
    [config?.genai],
  );

  return useMemo(
    () =>
      [
        {
          id: ID_LIVE,
          variant,
          icon: FaVideo,
          title: "menu.live.title",
          url: "/",
        },
        {
          id: ID_REVIEW,
          variant,
          icon: MdVideoLibrary,
          title: "menu.review",
          url: "/review",
        },
        {
          id: ID_EXPLORE,
          variant,
          icon: IoSearch,
          title: "menu.explore",
          url: "/explore",
        },
        {
          id: ID_PEOPLE,
          variant,
          icon: MdPeople,
          title: "menu.people",
          url: "/people",
        },
        {
          id: ID_EXPORT,
          variant,
          icon: FaCompactDisc,
          title: "menu.export",
          url: "/export",
        },
        {
          id: ID_PATHS,
          variant,
          icon: MdRoute,
          title: "menu.paths",
          url: "/paths",
          enabled: isDesktop,
        },
        {
          id: ID_PLAYGROUND,
          variant,
          icon: LuConstruction,
          title: "menu.uiPlayground",
          url: "/playground",
          enabled: ENV !== "production",
        },
        {
          id: ID_FACE_LIBRARY,
          variant,
          icon: TbFaceId,
          title: "menu.faceLibrary",
          url: "/faces",
          enabled: isDesktop && config?.face_recognition.enabled && isAdmin,
        },
        {
          id: ID_CLASSIFICATION,
          variant,
          icon: MdCategory,
          title: "menu.classification",
          url: "/classification",
          enabled: isDesktop && isAdmin,
        },
        {
          id: ID_CHAT,
          variant,
          icon: MdChat,
          title: "menu.chat",
          url: "/chat",
          enabled: isDesktop && isAdmin && hasChatAgent,
        },
        {
          id: ID_PIPELINE,
          variant,
          icon: MdAccountTree,
          title: "menu.pipeline",
          url: "/pipeline",
          enabled: isDesktop && isAdmin,
        },
        {
          id: ID_LICENSE_PLATES,
          variant,
          icon: MdDirectionsCar,
          title: "menu.licensePlates",
          url: "/license-plates",
          enabled: isDesktop && isAdmin && config?.lpr?.enabled,
        },
        {
          id: ID_FEDERATION,
          variant,
          icon: MdHub,
          title: "menu.federation",
          url: "/federation",
          enabled: isDesktop && isAdmin,
        },
      ] as NavData[],
    [
      config?.face_recognition?.enabled,
      config?.lpr?.enabled,
      hasChatAgent,
      variant,
      isAdmin,
    ],
  );
}
