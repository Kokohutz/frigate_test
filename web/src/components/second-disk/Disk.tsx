import { ReactNode, useId } from "react";
import { useTranslation } from "react-i18next";
import { LuHardDrive } from "react-icons/lu";
import { useTimeText } from "@/hooks/use-time-text";
import { cn } from "@/lib/utils";
import { DiskContents, DiskSpace } from "@/types/secondDisk";
import { getShortUnitSize } from "@/utils/storageUtil";

type DiskProps = {
  name: string;
  /** Its folder inside the container. */
  path?: string;
  children: ReactNode;
};

/** One of the two disks that recordings are on. */
export function Disk({ name, path, children }: DiskProps) {
  const id = useId();

  return (
    <section
      aria-labelledby={id}
      className="flex min-w-0 flex-1 flex-col gap-3 text-sm"
    >
      <div className="flex items-center gap-2.5">
        <LuHardDrive
          aria-hidden
          className="size-5 shrink-0 text-primary-variant"
        />
        <div className="min-w-0">
          <h3 id={id} className="font-medium">
            {name}
          </h3>
          {path && (
            <p
              className="truncate text-xs text-muted-foreground"
              title={path}
              translate="no"
            >
              {path}
            </p>
          )}
        </div>
      </div>
      {children}
    </section>
  );
}

type DiskUsageProps = {
  space: DiskSpace;
  recordings: DiskContents;
};

/** What takes up the room on a disk, as a bar. */
export function DiskBar({ space, recordings }: DiskUsageProps) {
  const others = getOthers(space, recordings);
  // some file systems keep a part for themselves
  const all = recordings.size + others + space.free || 1;

  return (
    <div aria-hidden className="flex h-3 gap-0.5 overflow-hidden rounded-[4px]">
      <Part share={recordings.size / all} className={RECORDINGS} />
      <Part share={others / all} className={OTHERS} />
      <div className="flex-1 bg-secondary" />
    </div>
  );
}

function getOthers(space: DiskSpace, recordings: DiskContents): number {
  return Math.max(0, space.used - recordings.size);
}

/** What takes up the room on a disk, and what's left. */
export function DiskUsage({ space, recordings }: DiskUsageProps) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const format = (size: number) => getShortUnitSize(size, i18n.language);

  return (
    <>
      <DiskBar space={space} recordings={recordings} />
      <dl className="flex flex-col gap-1.5">
        <Row
          color={RECORDINGS}
          name={t("secondDisk.recordings")}
          note={<Days recordings={recordings} />}
        >
          {format(recordings.size)}
        </Row>
        <Row color={OTHERS} name={t("secondDisk.others")}>
          {format(getOthers(space, recordings))}
        </Row>
        <Row
          color="bg-secondary ring-1 ring-inset ring-muted-foreground/50"
          name={t("secondDisk.free")}
        >
          {t("secondDisk.of", {
            size: format(space.free),
            total: format(space.total),
          })}
        </Row>
      </dl>
    </>
  );
}

const RECORDINGS = "bg-[#257de0] dark:bg-[#338ced]";
const OTHERS = "bg-[#8a8f98]";

function Part({ share, className }: { share: number; className: string }) {
  return (
    share > 0 && (
      <div
        className={cn("min-w-0.5 transition-[width] duration-500", className)}
        style={{ width: `${share * 100}%` }}
      />
    )
  );
}

/** From when the recordings are. */
function Days({ recordings }: { recordings: DiskContents }) {
  const { t } = useTranslation(["views/settings"]);
  const timeText = useTimeText();
  const { oldest, newest } = recordings;

  if (oldest === null || newest === null) {
    return t("secondDisk.none");
  }

  const [from, to] = [timeText(oldest, "day"), timeText(newest, "day")];
  return from === to ? from : t("secondDisk.fromTo", { from, to });
}

type RowProps = {
  color: string;
  name: string;
  note?: ReactNode;
  children: ReactNode;
};

function Row({ color, name, note, children }: RowProps) {
  return (
    <div className="flex items-start gap-2">
      <span
        aria-hidden
        className={cn("mt-[5px] size-2.5 shrink-0 rounded-[3px]", color)}
      />
      <dt className="min-w-0 flex-1">
        {name}
        {note && (
          <span className="block text-xs text-muted-foreground">{note}</span>
        )}
      </dt>
      <dd className="shrink-0 text-right tabular-nums">{children}</dd>
    </div>
  );
}
