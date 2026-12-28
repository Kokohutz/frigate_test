import { useTranslation } from "react-i18next";
import { LuDownload } from "react-icons/lu";
import { baseUrl } from "@/api/baseUrl";
import { Button } from "@/components/ui/button";
import {
  AUTOMATION_NAMES,
  getAutomationUrl,
  getHomeAssistantLink,
} from "@/lib/homeAssistant";
import OutsideLink from "./OutsideLink";

/** What people would otherwise have to put together themselves in Home Assistant. */
export default function Automations() {
  const { t } = useTranslation(["views/homeAssistant"]);

  return (
    <ul className="divide-y divide-border">
      {AUTOMATION_NAMES.map((name) => {
        const title = t(`automations.${name}.title`);
        return (
          <li
            key={name}
            className="flex flex-wrap items-center gap-x-6 gap-y-3 py-4 text-sm first:pt-0 last:pb-0"
          >
            <div className="flex min-w-[min(14rem,100%)] flex-1 flex-col gap-0.5">
              <span className="font-medium">{title}</span>
              <p className="text-pretty text-muted-foreground">
                {t(`automations.${name}.desc`)}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <OutsideLink
                href={getHomeAssistantLink("blueprint_import", {
                  blueprint_url: getAutomationUrl(name),
                })}
                label={t("automations.addOne", { name: title })}
              >
                {t("automations.add")}
              </OutsideLink>
              <Button asChild className="gap-2" variant="ghost" size="sm">
                <a
                  href={`${baseUrl}home-assistant/${name}.yaml`}
                  download={`${name}.yaml`}
                  aria-label={t("automations.downloadOne", { name: title })}
                >
                  <LuDownload aria-hidden className="size-4" />
                  {t("automations.download")}
                </a>
              </Button>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
