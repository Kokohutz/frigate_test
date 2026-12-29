import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LuTriangleAlert } from "react-icons/lu";
import Heading from "@/components/ui/heading";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  getPlace,
  getVisibleTopics,
  partKey,
  viewsOf,
  type SettingsPart,
} from "@/lib/settings/topics";
import { cn } from "@/lib/utils";
import type { SettingsType } from "@/types/settings";

type SettingsPageHeadProps = {
  view: SettingsType;
  /** Whether the title is already somewhere else on the screen. */
  hasTitle?: boolean;
  isVisible: (view: SettingsType) => boolean;
  /** Whether the server's processor can't run this. */
  cantRun?: boolean;
  renderMarks: (views: SettingsType[]) => ReactNode;
  cameraSelect: ReactNode;
  onOpen: (view: SettingsType) => void;
};

/**
 * What a page is for, its parts, and the switch between the settings for all
 * cameras and those of a single one.
 */
export default function SettingsPageHead({
  view,
  hasTitle = false,
  isVisible,
  cantRun = false,
  renderMarks,
  cameraSelect,
  onOpen,
}: SettingsPageHeadProps) {
  const { t } = useTranslation(["views/settings"]);
  const place = getPlace(view);
  if (!place) {
    return null;
  }

  const page = getVisibleTopics(isVisible)
    .flatMap(({ pages }) => pages)
    .find(({ key }) => key === place.page.key);
  const parts = page?.parts ?? [];
  const part = parts.find((part) => viewsOf(part).includes(view));
  const isForOneCamera = part?.camera === view;

  const openPart = (next: SettingsPart) => {
    const same = isForOneCamera ? next.camera : next.all;
    onOpen(same ?? viewsOf(next)[0]);
  };

  return (
    <div className="mb-4 flex flex-col gap-3 border-b border-secondary px-1 pb-4 md:pr-4">
      <div>
        {!hasTitle && (
          <Heading as="h2" className="mb-1 text-xl">
            {t(`pages.${place.page.key}.title`)}
          </Heading>
        )}
        <p className="max-w-prose text-pretty text-sm text-muted-foreground">
          {t(`pages.${place.page.key}.description`)}
        </p>
      </div>

      {cantRun && (
        <Alert variant="warning">
          <LuTriangleAlert className="size-4" />
          <AlertTitle>{t("needsAvx.title")}</AlertTitle>
          <AlertDescription>{t("needsAvx.description")}</AlertDescription>
        </Alert>
      )}

      {(parts.length > 1 || part?.camera) && (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          {parts.length > 1 && part && (
            <ToggleGroup
              type="single"
              size="sm"
              className="flex-wrap justify-start"
              aria-label={t("scope.partsLabel")}
              value={partKey(part)}
              onValueChange={(key) => {
                const next = parts.find((part) => partKey(part) === key);
                if (next) {
                  openPart(next);
                }
              }}
            >
              {parts.map((item) => (
                <ToggleGroupItem
                  key={partKey(item)}
                  value={partKey(item)}
                  className={cn(
                    "h-9 gap-2 px-3",
                    item !== part && "text-muted-foreground",
                  )}
                >
                  {/* a viewer may see only a half of it, the name stays */}
                  {t(`parts.${partKey(fullPart(item))}`)}
                  {renderMarks(viewsOf(item))}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
          )}
          {part?.camera && (
            <div className="flex flex-wrap items-center gap-2">
              {part.all && (
                <ToggleGroup
                  type="single"
                  size="sm"
                  className="gap-0 rounded-md bg-secondary p-0.5"
                  aria-label={t("scope.label")}
                  value={isForOneCamera ? "one" : "all"}
                  onValueChange={(scope) => {
                    const next = scope === "one" ? part.camera : part.all;
                    if (scope && next) {
                      onOpen(next);
                    }
                  }}
                >
                  {(["all", "one"] as const).map((scope) => (
                    <ToggleGroupItem
                      key={scope}
                      value={scope}
                      className="h-8 rounded-[5px] px-3 text-muted-foreground data-[state=on]:bg-background data-[state=on]:text-primary data-[state=on]:shadow-sm"
                    >
                      {t(`scope.${scope}`)}
                    </ToggleGroupItem>
                  ))}
                </ToggleGroup>
              )}
              {isForOneCamera && cameraSelect}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function fullPart(part: SettingsPart): SettingsPart {
  return getPlace(partKey(part))?.part ?? part;
}
