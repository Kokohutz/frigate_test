import { type ReactNode, useId } from "react";
import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuChevronRight, LuSettings } from "react-icons/lu";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import type { CameraConfig } from "@/types/frigateConfig";
import { capitalizeAll, formatList } from "@/utils/stringUtil";

type StationProps = {
  /** Its place on the map. */
  area: string;
  icon: IconType;
  title: string;
  /** The page that has all about it. */
  to: string;
  /** Where to change how it works. */
  settings: { to: string; text: string };
  children: ReactNode;
};

/** One of the places that pictures pass on their way from the cameras. */
export default function Station({
  area,
  icon: Icon,
  title,
  to,
  settings,
  children,
}: StationProps) {
  const id = useId();

  return (
    <section
      aria-labelledby={id}
      className="flex min-w-0 flex-col gap-4 rounded-lg bg-background_alt p-3 text-sm md:rounded-2xl md:p-4"
      style={{ gridArea: area }}
      data-testid={`station-${area}`}
    >
      <div className="flex items-center gap-2.5">
        <Icon aria-hidden className="size-5 shrink-0 text-muted-foreground" />
        <h2 id={id} className="min-w-0 flex-1 font-medium">
          <Link
            to={to}
            className="group inline-flex max-w-full items-center gap-1 rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
          >
            <span className="truncate">{title}</span>
            <LuChevronRight
              aria-hidden
              className="size-4 shrink-0 text-muted-foreground transition-transform duration-200 group-hover:translate-x-0.5 motion-reduce:transition-none"
            />
          </Link>
        </h2>
        <Button
          asChild
          variant="ghost"
          size="icon"
          className="-my-1.5 -mr-1.5 size-8 shrink-0"
        >
          <Link
            to={settings.to}
            aria-label={settings.text}
            title={settings.text}
          >
            <LuSettings className="size-4" />
          </Link>
        </Button>
      </div>
      {children}
    </section>
  );
}

type TroubleProps = {
  children: ReactNode;
  /** What helps, and where that is. */
  action?: { to: string; text: string };
};

/** What keeps a station from doing its part. */
export function Trouble({ children, action }: TroubleProps) {
  return (
    <p className="flex items-start gap-2" data-testid="trouble">
      <FaTriangleExclamation
        aria-hidden
        className="mt-[3px] size-3.5 shrink-0 text-yellow-500"
      />
      <span className="min-w-0 text-pretty [overflow-wrap:anywhere]">
        {children} {action && <TextLink {...action} />}
      </span>
    </p>
  );
}

/** A link inside of a sentence, or right after it. */
export function TextLink({ to, text }: { to: string; text: string }) {
  return (
    <Link
      to={to}
      className="rounded-sm text-primary underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
    >
      {text}
    </Link>
  );
}

type FactProps = {
  /** Already written the way it's shown. */
  value: string;
  unit: string;
};

/** The number that says most about a station. */
export function Fact({ value, unit }: FactProps) {
  return (
    <p className="flex flex-wrap items-baseline gap-x-1.5">
      <span className="text-3xl font-semibold tabular-nums text-primary">
        {value}
      </span>
      <span className="text-muted-foreground">{unit}</span>
    </p>
  );
}

/** Something that needs no more than a word or two. */
export function Detail({ name, value }: { name: string; value: string }) {
  return (
    <p className="flex flex-wrap justify-between gap-x-3">
      <span>{name}</span>
      <span className="min-w-0 text-pretty text-muted-foreground [overflow-wrap:anywhere]">
        {value}
      </span>
    </p>
  );
}

/** With more cameras, it's enough to know how many. */
const FEW = 2;

type LeftOutProps = {
  name: string;
  /** Those that a station has nothing to do with. */
  cameras: CameraConfig[];
};

/** Tells that some cameras go without something, which may well be on purpose. */
export function LeftOut({ name, cameras }: LeftOutProps) {
  const { t } = useTranslation(["views/pipeline"]);

  return (
    cameras.length > 0 && (
      <Detail
        name={name}
        value={
          cameras.length > FEW
            ? t("cameras.count", { count: cameras.length })
            : formatList(
                cameras.map((camera) =>
                  capitalizeAll(resolveCameraName(undefined, camera)),
                ),
              )
        }
      />
    )
  );
}
