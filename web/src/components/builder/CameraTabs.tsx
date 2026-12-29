import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import type { Scope } from "@/lib/builder/cards";
import { dropProps, useDrag } from "@/lib/builder/drag";
import { isArea } from "@/lib/builder/blocks";
import { cn } from "@/lib/utils";
import type { CameraConfig } from "@/types/frigateConfig";

type CameraTabsProps = {
  cameras: CameraConfig[];
  scope: Scope;
  cameraText: (camera: string) => string;
  onChange: (scope: Scope) => void;
};

/** Which camera the blocks are for. They can be dropped here, too. */
export default function CameraTabs({
  cameras,
  scope,
  cameraText,
  onChange,
}: CameraTabsProps) {
  const { t } = useTranslation(["views/builder"]);
  const drag = useDrag();

  const tab = (value: Scope, text: string, picture?: string) => {
    const isOver = drag?.target?.place === null && drag.target.scope === value;
    const canDrop = value !== null || !drag || !isArea(drag.kind);

    return (
      <button
        key={value ?? "*"}
        type="button"
        {...dropProps(value, false)}
        aria-pressed={scope === value}
        onClick={() => onChange(value)}
        className={cn(
          "flex min-h-12 shrink-0 items-center gap-2.5 rounded-lg border-2 bg-secondary p-1 pr-3 text-sm font-medium transition-[border-color,opacity]",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
          !picture && "pl-3",
          isOver && canDrop
            ? "border-selected ring-2 ring-selected"
            : scope === value
              ? "border-selected"
              : "border-transparent hover:border-secondary-highlight",
          !canDrop && "opacity-50",
        )}
      >
        {picture && (
          <img
            alt=""
            draggable={false}
            loading="lazy"
            src={picture}
            className="h-9 w-14 rounded object-cover"
          />
        )}
        <span className="max-w-40 truncate">{text}</span>
      </button>
    );
  };

  return (
    <div
      role="group"
      aria-label={t("cameras")}
      className="scrollbar-container -mx-0.5 flex gap-2 overflow-x-auto p-0.5"
    >
      {cameras.length > 1 && tab(null, t("allCameras"))}
      {cameras.map(({ name }) =>
        tab(
          name,
          cameraText(name),
          `${baseUrl}api/${name}/latest.webp?height=72`,
        ),
      )}
    </div>
  );
}
