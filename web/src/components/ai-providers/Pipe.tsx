import { Fragment } from "react";
import { useTranslation } from "react-i18next";
import { LuArrowRight } from "react-icons/lu";
import { NEEDS } from "@/lib/ai-providers/plan";
import type { GenAIRole } from "@/types/frigateConfig";

type PipeProps = {
  job: GenAIRole;
  /** Who does the job, null if that's Frigate itself. */
  name: string | null;
  /** Who looks at the pictures for it. */
  picturesBy: string | null;
};

/** The way of a picture or a sound through everybody who works on it. */
export default function Pipe({ job, name, picturesBy }: PipeProps) {
  const { t } = useTranslation(["views/aiProviders"]);
  const who = name ?? t("server");
  const isHelped = !!picturesBy && NEEDS[job].pictures !== "none";
  const steps = [
    { text: t(`pipe.${job}.in`) },
    ...(isHelped ? [{ who: picturesBy, text: t("pipe.looks") }] : []),
    { who, text: t(`pipe.${job}.does`) },
    { text: t(`pipe.${job}.out`) },
  ];

  return (
    <ol
      aria-label={t("pipe.title")}
      className="flex flex-wrap items-center gap-x-2 gap-y-2 text-sm"
    >
      {steps.map(({ who, text }, index) => (
        <Fragment key={index}>
          {index > 0 && (
            <li aria-hidden className="text-muted-foreground">
              <LuArrowRight className="size-4" />
            </li>
          )}
          {who ? (
            <li className="min-w-0 max-w-full rounded-md bg-secondary px-3 py-1.5">
              <span className="font-medium [overflow-wrap:anywhere]">
                {who}
              </span>{" "}
              <span className="text-muted-foreground">{text}</span>
            </li>
          ) : (
            <li>{text}</li>
          )}
        </Fragment>
      ))}
    </ol>
  );
}
