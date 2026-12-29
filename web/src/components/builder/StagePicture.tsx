import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import PictureFrame from "@/components/detection/PictureFrame";
import ShapeEditor from "@/components/paths/ShapeEditor";
import LivePlayer from "@/components/player/LivePlayer";
import type { BuilderText } from "@/hooks/use-builder-text";
import type { LiveObjects } from "@/hooks/use-device-detection";
import type { CameraStream } from "@/hooks/use-group-streams";
import { useSize } from "@/hooks/use-size";
import { areaAt } from "@/lib/builder/areas";
import { isArea } from "@/lib/builder/blocks";
import type { AreaCard } from "@/lib/builder/cards";
import { dropProps, useDrag } from "@/lib/builder/drag";
import { judgeArea, type Outcome } from "@/lib/builder/trials";
import { type Area, isInside } from "@/lib/paths/hits";
import type { Way } from "@/lib/paths/way";
import { cn } from "@/lib/utils";
import type { CameraConfig } from "@/types/frigateConfig";
import type { LivePlayerError } from "@/types/live";
import TrialPanel, { type TrialPanelProps } from "./TrialPanel";

/** How often to look who stands in an area, in milliseconds. */
const LIT_INTERVAL = 250;

type Position = { isAtTop: boolean };

type StagePictureProps = {
  camera: CameraConfig;
  name: string;
  stream: CameraStream;
  /** It's the only one, so its areas can be changed. */
  isAlone: boolean;
  isVisible: boolean;
  areas: AreaCard[];
  /** The ones that don't do what they're for. */
  badAreas: ReadonlySet<string>;
  ways: Way[];
  movement: Record<string, number>;
  trial: (TrialPanelProps & Position) | null;
  text: BuilderText;
  onMove: (card: AreaCard, area: Area, isDone: boolean) => void;
  onError: (camera: string, error: LivePlayerError) => void;
  onReset: (camera: string) => void;
};

/** The live picture of a camera, with its areas on top. Blocks can be dropped here. */
export default function StagePicture({
  camera,
  name,
  stream,
  isAlone,
  isVisible,
  areas,
  badAreas,
  ways,
  movement,
  trial,
  text,
  onMove,
  onError,
  onReset,
}: StagePictureProps) {
  const { t } = useTranslation(["views/builder"]);
  const [ref, size] = useSize();
  const [liveObjects, setLiveObjects] = useState<LiveObjects | null>(null);
  const lit = useLitAreas(areas, liveObjects);
  const aspect = camera.detect.width / camera.detect.height;

  const handleError = useCallback(
    (error: LivePlayerError) => onError(camera.name, error),
    [camera.name, onError],
  );
  const handleReset = useCallback(
    () => onReset(camera.name),
    [camera.name, onReset],
  );

  return (
    <div
      role="group"
      aria-label={t("stage.picture", { camera: name })}
      {...dropProps(camera.name, true)}
      ref={ref}
      className="relative w-full overflow-hidden rounded-lg bg-neutral-950"
      style={{ aspectRatio: aspect }}
    >
      <LivePlayer
        className="absolute inset-0 size-full rounded-none bg-neutral-950 md:rounded-none"
        cameraConfig={camera}
        streamName={stream.name}
        preferredLiveMode={stream.mode}
        autoLive
        showStillWithoutActivity={!isAlone}
        keepLive={isAlone}
        useWebGL={stream.useWebGL}
        windowVisible={isVisible}
        playInBackground={false}
        hideChips
        onError={handleError}
        onResetLiveMode={handleReset}
        onLiveObjects={isAlone ? setLiveObjects : undefined}
      />
      <PictureFrame aspect={aspect} className="z-20">
        {isAlone &&
          size.width > 0 &&
          areas.map((card) => (
            <div key={card.id}>
              <ShapeEditor
                shape={{ kind: "area", places: [...card.area] }}
                size={size}
                tone={
                  badAreas.has(card.id)
                    ? "bad"
                    : card.kind === "zone"
                      ? "good"
                      : "muted"
                }
                label={card.title}
                isLit={lit.has(card.id)}
                onChange={({ places }, isDone) => onMove(card, places, isDone)}
              />
              <AreaLabel card={card} />
            </div>
          ))}
      </PictureFrame>
      {!isAlone && (
        <span className="pointer-events-none absolute left-2 top-2 z-20 max-w-[calc(100%-1rem)] truncate rounded-full bg-black/65 px-2.5 py-0.5 text-sm font-medium text-white">
          {name}
        </span>
      )}
      {trial && <StageTrial {...trial} />}
      <DropHint
        camera={camera}
        name={name}
        ways={ways}
        movement={movement}
        text={text}
      />
    </div>
  );
}

/** Its name, at the corner that's highest. */
function AreaLabel({ card }: { card: AreaCard }) {
  const [x, y] = card.area.reduce((best, place) =>
    place[1] < best[1] || (place[1] === best[1] && place[0] < best[0])
      ? place
      : best,
  );

  return (
    <span
      aria-hidden
      className="pointer-events-none absolute max-w-[40%] truncate rounded bg-black/65 px-1.5 text-xs font-medium leading-5 text-white"
      style={{
        left: `${Math.min(x, 0.75) * 100}%`,
        top: `${y * 100}%`,
        // below the edge of the picture if there's no room above
        transform:
          y > 0.12 ? "translateY(calc(-100% - 10px))" : "translate(14px, 10px)",
      }}
    >
      {card.title}
    </span>
  );
}

/** How the test goes. It's out of the way while the next block is dragged. */
function StageTrial({ isAtTop, ...trial }: TrialPanelProps & Position) {
  if (useDrag()) {
    return null;
  }

  return (
    <TrialPanel
      {...trial}
      className={cn(
        // dense enough that the names on the video don't shine through
        "pointer-events-none absolute inset-x-2 z-20 hidden bg-neutral-950/95 [@container_(min-width:640px)]:flex",
        isAtTop
          ? "top-2 slide-in-from-top-2"
          : "bottom-2 slide-in-from-bottom-2",
      )}
    />
  );
}

type DropHintProps = Pick<
  StagePictureProps,
  "camera" | "name" | "ways" | "movement" | "text"
>;

/** What happens if the block is dropped here. An area shows right away what it'd do. */
function DropHint({ camera, name, ways, movement, text }: DropHintProps) {
  const { t } = useTranslation(["views/builder"]);
  const drag = useDrag();
  const kind = drag?.kind;
  const target = drag?.target?.scope === camera.name ? drag.target : null;
  const place = target?.place;

  const preview = useMemo(() => {
    if (!kind || !isArea(kind) || !place) {
      return null;
    }

    const area = areaAt(kind, place);
    return { kind, area, outcome: judgeArea({ kind, area }, ways, movement) };
  }, [kind, movement, place, ways]);

  if (!drag) {
    return null;
  }

  return (
    <div
      className={cn(
        "pointer-events-none absolute inset-0 z-30 rounded-lg transition-colors",
        target?.place
          ? "ring-[3px] ring-inset ring-selected"
          : "grid place-items-center bg-black/30",
      )}
    >
      {preview ? (
        <>
          <svg
            className="absolute inset-0 size-full"
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
          >
            <polygon
              points={preview.area
                .map(([x, y]) => `${x * 100},${y * 100}`)
                .join(" ")}
              vectorEffect="non-scaling-stroke"
              strokeDasharray="8 6"
              className={cn(
                "stroke-[3]",
                isGood(preview.outcome)
                  ? "fill-green-400/25 stroke-green-400"
                  : "fill-red-400/25 stroke-red-400",
              )}
            />
          </svg>
          <p
            className={cn(
              "absolute inset-x-0 text-pretty bg-black/90 px-3 py-2 text-center text-sm font-medium text-white",
              // where the block and the finger don't cover it
              place && place[1] < 0.6 ? "bottom-0" : "top-0",
            )}
          >
            {text.findingText(
              { kind: preview.kind } as AreaCard,
              preview.outcome.finding,
              camera.name,
              0,
            )}
          </p>
        </>
      ) : (
        <p
          className={cn(
            "bg-black/90 px-4 py-2 text-center text-sm font-medium text-white",
            // what's dragged covers the middle
            target ? "absolute inset-x-0 top-0" : "rounded-full",
          )}
        >
          {t("drop.here", { camera: name })}
        </p>
      )}
    </div>
  );
}

function isGood({ state }: Outcome): boolean {
  return state === "good";
}

/** The areas in which somebody stands right now. */
function useLitAreas(
  areas: AreaCard[],
  liveObjects: LiveObjects | null,
): ReadonlySet<string> {
  const [lit, setLit] = useState<string>("");

  useEffect(() => {
    if (!liveObjects) {
      setLit("");
      return;
    }

    const timer = window.setInterval(() => {
      // where they stand is what counts, at the bottom of their box
      const feet = liveObjects.tracker
        .at()
        .filter(({ isStill }) => !isStill)
        .map(({ box }): [number, number] => [(box[0] + box[2]) / 2, box[3]]);
      setLit(
        areas
          .filter(
            ({ kind, area }) =>
              kind === "zone" && feet.some((place) => isInside(place, area)),
          )
          .map(({ id }) => id)
          .join("\n"),
      );
    }, LIT_INTERVAL);

    return () => window.clearInterval(timer);
  }, [areas, liveObjects]);

  return useMemo(() => new Set(lit.split("\n")), [lit]);
}
