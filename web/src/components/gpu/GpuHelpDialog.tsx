import { ReactNode, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { LuExternalLink } from "react-icons/lu";
import { Link } from "react-router-dom";
import CopyableCode from "@/components/CopyableCode";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { useGpuReason } from "@/hooks/use-gpu-reason";
import { getGpuHelp, showGpuHelp, subscribeGpuHelp } from "@/lib/gpu/help";
import { adviceFor, GpuTrouble, lookAround, reportOf } from "@/lib/gpu/trouble";

/** Pages can't link to these, so they have to be copied. */
const FLAGS = [
  { name: "Vulkan", address: "chrome://flags/#enable-vulkan" },
  {
    name: "Default ANGLE Vulkan",
    address: "chrome://flags/#default-angle-vulkan",
  },
  { name: "Vulkan from ANGLE", address: "chrome://flags/#vulkan-from-angle" },
];
const START_COMMAND =
  "google-chrome --use-angle=vulkan --enable-features=Vulkan";

/** Says how the browser can be made to use the GPU, wherever that was asked. */
export default function GpuHelpDialog() {
  const trouble = useSyncExternalStore(subscribeGpuHelp, getGpuHelp);

  return (
    <Dialog open={trouble !== null} onOpenChange={() => showGpuHelp(null)}>
      {trouble && <Help trouble={trouble} />}
    </Dialog>
  );
}

function Help({ trouble }: { trouble: GpuTrouble }) {
  const { t } = useTranslation(["views/live", "common"]);
  const { getLocaleDocUrl } = useDocDomain();
  const getReason = useGpuReason();
  const surroundings = lookAround();
  const advice = adviceFor(trouble, surroundings);

  return (
    <DialogContent className="scrollbar-container max-h-[calc(100dvh-2rem)] max-w-[min(36rem,calc(100vw-1rem))] overflow-y-auto">
      <DialogHeader>
        <DialogTitle>{t("gpuHelp.title")}</DialogTitle>
        <DialogDescription className="text-pretty">
          {getReason(trouble)}
        </DialogDescription>
      </DialogHeader>
      <div className="flex min-w-0 flex-col gap-6 text-sm">
        {advice === "linux" ? (
          <LinuxSteps isNvidia={/nvidia/i.test(surroundings.gpu ?? "")} />
        ) : (
          advice && (
            <p className="text-pretty">{t(`gpuHelp.advice.${advice}`)}</p>
          )
        )}
        <Link
          to={getLocaleDocUrl(
            "/configuration/browser_detection#if-the-gpu-isnt-used",
          )}
          target="_blank"
          rel="noopener noreferrer"
          className="flex w-fit items-center gap-2 text-selected hover:underline"
        >
          {t("readTheDocumentation", { ns: "common" })}
          <LuExternalLink className="size-3" />
        </Link>
        <details>
          <summary className="w-fit cursor-pointer text-muted-foreground">
            {t("gpuHelp.report")}
          </summary>
          <CopyableCode
            className="mt-2"
            code={reportOf(trouble)}
            label={t("gpuHelp.report")}
          />
        </details>
      </div>
    </DialogContent>
  );
}

function LinuxSteps({ isNvidia }: { isNvidia: boolean }) {
  const { t } = useTranslation(["views/live"]);

  return (
    <>
      {isNvidia && (
        <Way title={t("gpuHelp.linux.wayland.title")}>
          <p className="text-pretty">{t("gpuHelp.linux.wayland.text")}</p>
        </Way>
      )}
      <Way title={t("gpuHelp.linux.flags.title")}>
        <p className="text-pretty">{t("gpuHelp.linux.flags.text")}</p>
        <ul className="flex flex-col gap-3">
          {FLAGS.map(({ name, address }) => (
            <li key={address} className="flex flex-col gap-1">
              <span className="font-medium">{name}</span>
              <CopyableCode code={address} label={name} />
            </li>
          ))}
        </ul>
        <p className="text-pretty">{t("gpuHelp.linux.flags.restart")}</p>
        <p className="text-pretty text-muted-foreground">
          {t("gpuHelp.linux.flags.undo")}
        </p>
      </Way>
      <Way title={t("gpuHelp.linux.command.title")}>
        <p className="text-pretty">{t("gpuHelp.linux.command.text")}</p>
        <CopyableCode
          code={START_COMMAND}
          label={t("gpuHelp.linux.command.title")}
        />
      </Way>
    </>
  );
}

function Way({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-3">
      <h3 className="text-base font-medium">{title}</h3>
      {children}
    </section>
  );
}
