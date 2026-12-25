import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { REASON_ICONS } from "@/components/unusual/reasonIcons";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import { useWallClock } from "@/hooks/use-wall-clock";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { Happening } from "@/lib/auto-view/happenings";
import { titleOf } from "@/lib/auto-view/title";
import { reasonOf } from "@/lib/unusual";
import { cn } from "@/lib/utils";
import { CameraConfig } from "@/types/frigateConfig";
import { formatElapsedTime } from "@/utils/dateUtil";
import { getIconForLabel } from "@/utils/iconUtil";

const MAX_TITLES = 3;

/** A large screen is looked at from further away, and a small picture has little room. */
const SIZES = {
  large: {
    box: "bottom-4 left-4 gap-1 px-5 py-3",
    title: "text-2xl",
    camera: "text-lg",
  },
  medium: {
    box: "bottom-2 left-2 gap-0.5 px-3 py-2",
    title: "text-lg",
    camera: "text-sm",
  },
  small: {
    box: "bottom-1.5 left-1.5 px-2 py-1",
    title: "text-sm",
    camera: "text-xs",
  },
};

type AutoViewCaptionProps = {
  camera: CameraConfig;
  /** What goes on there, or what has just been over. */
  happenings: Happening[];
  isOver: boolean;
  /** The width of the picture, in pixels. */
  width: number;
};

/** Tells what goes on in a picture, and for how long already. */
export default function AutoViewCaption({
  camera,
  happenings,
  isOver,
  width,
}: AutoViewCaptionProps) {
  const { t } = useTranslation(["views/live"]);
  const cameraName = useCameraFriendlyName(camera);
  const { reasonText } = useUnusualText();
  const groups = groupByTitle(happenings);
  const reason = reasonOf(happenings);
  const ReasonIcon = reason && REASON_ICONS[reason];
  const others = groups.length - MAX_TITLES;
  const size =
    SIZES[width >= 1100 ? "large" : width >= 480 ? "medium" : "small"];

  return (
    <div
      className={cn(
        "absolute z-20 flex max-w-[calc(100%-1rem)] flex-col rounded-md bg-black/70 text-white",
        size.box,
      )}
    >
      {groups.length > 0 && (
        <div
          className={cn(
            "flex flex-wrap items-center gap-x-[0.7em] gap-y-1 font-medium",
            size.title,
          )}
        >
          {groups.slice(0, MAX_TITLES).map(({ first, title, count }) => (
            <span key={title} className="flex min-w-0 items-center gap-[0.4em]">
              {getIconForLabel(
                first.label,
                first.kind === "sound" ? "audio" : "object",
                "size-[0.85em] shrink-0",
              )}
              <span className="truncate smart-capitalize">
                {count > 1
                  ? t("autoView.several", { title, number: count })
                  : title}
              </span>
            </span>
          ))}
          {others > 0 && <span className="tabular-nums">+{others}</span>}
          {ReasonIcon && (
            <span className="flex items-center gap-[0.35em] rounded-full bg-white px-[0.65em] py-[0.1em] text-[max(0.75em,12px)] text-black">
              <ReasonIcon className="size-[1em] shrink-0" />
              {reasonText(reason)}
            </span>
          )}
          <span className="text-[max(0.75em,12px)] font-normal tabular-nums text-white/75">
            {isOver ? (
              t("autoView.over")
            ) : (
              <TimeSince
                time={Math.min(...happenings.map(({ since }) => since))}
              />
            )}
          </span>
        </div>
      )}
      <Link
        className={cn(
          "w-fit max-w-full truncate rounded-sm text-white/85 underline-offset-4 smart-capitalize hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white",
          size.camera,
        )}
        to={`/#${camera.name}`}
      >
        {cameraName}
      </Link>
    </div>
  );
}

function TimeSince({ time }: { time: number }) {
  const now = useWallClock(1000);
  return formatElapsedTime(Math.max(0, Math.round((now - time) / 1000)));
}

/** Three people take up no more room than one. */
function groupByTitle(happenings: Happening[]) {
  const groups = new Map<
    string,
    { first: Happening; title: string; count: number }
  >();

  for (const happening of happenings) {
    const title = titleOf(happening);
    const group = groups.get(title);

    if (group) {
      group.count++;
    } else {
      groups.set(title, { first: happening, title, count: 1 });
    }
  }

  return [...groups.values()];
}
