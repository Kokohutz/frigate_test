import { type ReactNode, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuMoon, LuVideo, LuVideoOff } from "react-icons/lu";
import { Link } from "react-router-dom";
import { baseUrl } from "@/api/baseUrl";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { Button } from "@/components/ui/button";
import { isCameraOffline } from "@/hooks/use-camera-activity";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import type { CameraNow } from "@/hooks/use-cameras-now";
import { usePageVisible } from "@/hooks/use-page-visible";
import { cn } from "@/lib/utils";
import type { CameraConfig } from "@/types/frigateConfig";
import type { FrigateStats } from "@/types/stats";
import { getTranslatedLabel } from "@/utils/i18n";
import { getIconForLabel } from "@/utils/iconUtil";
import { formatList } from "@/utils/stringUtil";
import Station, { Trouble } from "./Station";

/** With more cameras, somebody has to ask for the others. */
const MOST = 8;
/** Up to this many, there's room for large pictures. */
const FEW = 3;

/** How often a new picture is needed, in milliseconds. Each one costs the server a bit. */
const BUSY_INTERVAL = 4000;
const QUIET_INTERVAL = 60_000;

/** Fits the largest picture that's shown, on a sharp screen, too. */
const PICTURE_HEIGHT = 360;
const SMALL_PICTURE_HEIGHT = 180;

type CamerasStationProps = {
  cameras: CameraConfig[];
  now: Record<string, CameraNow>;
  stats?: FrigateStats;
};

/** Where everything begins: what the cameras see at the moment. */
export default function CamerasStation({
  cameras,
  now,
  stats,
}: CamerasStationProps) {
  const { t } = useTranslation(["views/pipeline"]);
  const [isAll, setIsAll] = useState(false);
  const isFew = cameras.length <= FEW;
  const missing = cameras.filter(
    ({ name }) => now[name]?.isOn && isCameraOffline(stats, name),
  );
  const missingName = useCameraFriendlyName(missing[0]);

  return (
    <Station
      area="cameras"
      icon={LuVideo}
      title={t("cameras.title")}
      to="/"
      settings={{
        to: "/settings?page=cameraManagement",
        text: t("cameras.settings"),
      }}
    >
      {missing.length > 0 && (
        <Trouble
          action={{
            to: `/settings?page=cameraFfmpeg&camera=${missing[0].name}`,
            text: t("cameras.check"),
          }}
        >
          {t("cameras.gone", { count: missing.length, camera: missingName })}
        </Trouble>
      )}
      {cameras.length === 0 ? (
        <div className="flex flex-col items-start gap-3 text-muted-foreground">
          <p>{t("cameras.none")}</p>
          <Button asChild size="sm" variant="select">
            <Link to="/settings?page=cameraManagement">{t("cameras.add")}</Link>
          </Button>
        </div>
      ) : (
        <ul
          className={cn(
            "grid grid-cols-2 gap-x-3 gap-y-4",
            isFew
              ? "md:grid-cols-3 xl:grid-cols-1"
              : "md:grid-cols-4 xl:grid-cols-2",
          )}
        >
          {cameras.slice(0, isAll ? undefined : MOST).map((camera, index) => (
            <Camera
              key={camera.name}
              className={
                // an odd one gets a row of its own on phones
                isFew && index === 0 && cameras.length % 2 === 1
                  ? "max-md:col-span-2"
                  : ""
              }
              camera={camera}
              now={now[camera.name]}
              isOffline={isCameraOffline(stats, camera.name)}
              isResting={!!stats?.cameras[camera.name]?.rest?.resting}
              isLarge={isFew}
            />
          ))}
        </ul>
      )}
      {cameras.length > MOST && (
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-auto self-start p-0 underline underline-offset-2"
          onClick={() => setIsAll(!isAll)}
        >
          {isAll
            ? t("cameras.fewer")
            : t("cameras.more", { number: cameras.length })}
        </Button>
      )}
    </Station>
  );
}

type CameraProps = {
  className: string;
  camera: CameraConfig;
  /** Missing until the first moment is over. */
  now?: CameraNow;
  isOffline: boolean;
  isResting: boolean;
  isLarge: boolean;
};

function Camera({
  className,
  camera,
  now,
  isOffline,
  isResting,
  isLarge,
}: CameraProps) {
  const isGone = !now?.isOn || isOffline;

  return (
    <li className={cn("min-w-0", className)}>
      <Link
        to={`/#${camera.name}`}
        className="group flex flex-col gap-1.5 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
      >
        <span className="relative block aspect-video overflow-hidden rounded-lg bg-black">
          {!isGone && (
            <Picture
              camera={camera}
              height={isLarge ? PICTURE_HEIGHT : SMALL_PICTURE_HEIGHT}
              interval={
                now.isMoving || now.objects.some(({ isStill }) => !isStill)
                  ? BUSY_INTERVAL
                  : QUIET_INTERVAL
              }
            />
          )}
          {now && isGone && (
            <LuVideoOff
              aria-hidden
              className="absolute inset-0 m-auto size-6 text-neutral-400"
            />
          )}
        </span>
        <span className="flex min-w-0 flex-col">
          <CameraNameLabel
            camera={camera}
            className="truncate font-medium leading-snug smart-capitalize"
          />
          <State now={now} isOffline={isOffline} isResting={isResting} />
        </span>
      </Link>
    </li>
  );
}

type PictureProps = {
  camera: CameraConfig;
  /** How high it's needed, in pixels. */
  height: number;
  interval: number;
};

/** The latest picture of a camera. The last one stays until there's a new one. */
function Picture({ camera: { name, detect }, height, interval }: PictureProps) {
  const isVisible = usePageVisible();
  const [time, setTime] = useState(() => Date.now());

  useEffect(() => {
    if (!isVisible) {
      return;
    }

    setTime(Date.now());
    const timer = window.setInterval(() => setTime(Date.now()), interval);
    return () => window.clearInterval(timer);
  }, [interval, isVisible]);

  return (
    <img
      className={cn(
        "size-full transition-opacity duration-200 group-hover:opacity-80",
        // too much of an upright picture would be cut off
        detect.width > detect.height ? "object-cover" : "object-contain",
      )}
      // it takes the server much longer to make a WebP picture
      src={`${baseUrl}api/${name}/latest.jpg?height=${height}&cache=${time}`}
      alt=""
    />
  );
}

type StateProps = Pick<CameraProps, "now" | "isOffline" | "isResting">;

/** What there is to see, or why there's nothing. */
function State({ now, isOffline, isResting }: StateProps) {
  const { t } = useTranslation(["views/pipeline"]);

  if (!now) {
    // the line stays free for it
    return <span aria-hidden className="h-5" />;
  }

  if (!now.isOn) {
    return <Line>{t("cameras.off")}</Line>;
  }

  if (isOffline) {
    return (
      <Line isImportant>
        <FaTriangleExclamation
          aria-hidden
          className="size-3 shrink-0 text-yellow-500"
        />
        {t("cameras.offline")}
      </Line>
    );
  }

  if (now.objects.length > 0) {
    return <Objects objects={now.objects} />;
  }

  if (now.isMoving) {
    return <Line isImportant>{t("cameras.motion")}</Line>;
  }

  return isResting ? (
    <Line>
      <LuMoon aria-hidden className="size-3.5 shrink-0" />
      {t("cameras.resting")}
    </Line>
  ) : (
    <Line>{t("cameras.quiet")}</Line>
  );
}

type LineProps = {
  isImportant?: boolean;
  children: ReactNode;
};

function Line({ isImportant, children }: LineProps) {
  return (
    <span
      className={cn(
        "flex min-h-5 items-center gap-1.5 text-xs",
        isImportant ? "text-primary-variant" : "text-muted-foreground",
      )}
    >
      {children}
    </span>
  );
}

/** Everything that's in the picture, one icon for each kind. */
function Objects({ objects }: Pick<CameraNow, "objects">) {
  const counts = new Map<string, number>();

  for (const { label } of objects) {
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }

  const kinds = [...counts].sort(([a], [b]) => a.localeCompare(b));

  return (
    <Line isImportant>
      <span className="sr-only">
        {formatList(
          kinds.map(([label, count]) =>
            count > 1
              ? `${count} × ${getTranslatedLabel(label)}`
              : getTranslatedLabel(label),
          ),
        )}
      </span>
      <span aria-hidden className="flex flex-wrap gap-x-2.5">
        {kinds.map(([label, count]) => (
          <span
            key={label}
            className="flex items-center gap-1 tabular-nums"
            title={getTranslatedLabel(label)}
          >
            {getIconForLabel(label, "object", "size-3.5")}
            {count > 1 && count}
          </span>
        ))}
      </span>
    </Line>
  );
}
