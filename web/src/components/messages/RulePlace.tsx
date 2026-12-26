import { type CSSProperties, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import PictureFrame from "@/components/detection/PictureFrame";
import DirectionArrow from "@/components/paths/DirectionArrow";
import ShapeEditor from "@/components/paths/ShapeEditor";
import WaysCanvas from "@/components/paths/WaysCanvas";
import ToggleChips, { type ChipOption } from "@/components/input/ToggleChips";
import { useTimezone } from "@/hooks/use-date-utils";
import { useDirectionText } from "@/hooks/use-direction-text";
import { useSize } from "@/hooks/use-size";
import { useWallClock } from "@/hooks/use-wall-clock";
import { useWays } from "@/hooks/use-ways";
import { startOfHour } from "@/lib/paths/bins";
import { angleTo } from "@/lib/paths/direction";
import type { Line } from "@/lib/paths/hits";
import { placeArea, placeLine } from "@/lib/paths/placement";
import type { Shape } from "@/lib/paths/shape";
import { isThere } from "@/lib/paths/way";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type { MessageRule } from "@/types/messages";

const HOUR = 3600;
const DAY = 24 * HOUR;

type Direction = MessageRule["direction"];

type RulePlaceProps = {
  config: FrigateConfig;
  camera: CameraConfig;
  kind: Shape["kind"];
  /** Null if it's to be put where most of them go through. */
  shape: Shape | null;
  onShape: (shape: Shape) => void;
  direction: Direction;
  onDirection: (direction: Direction) => void;
};

/** A line or an area on the picture of a camera, with everybody's ways of today. */
export default function RulePlace({
  config,
  camera: { name, detect },
  kind,
  shape,
  onShape,
  direction,
  onDirection,
}: RulePlaceProps) {
  const { t } = useTranslation(["views/messages"]);
  const timezone = useTimezone(config);
  const hour = startOfHour(useWallClock(HOUR * 1000) / 1000, timezone);
  const { ways, progress, hasFailed } = useWays(name, hour - DAY, hour + HOUR);
  const aspect = detect.width / detect.height;
  const [ref, size] = useSize();
  const [hasPicture, setHasPicture] = useState(true);
  // while somebody drags it
  const [moving, setMoving] = useState<Shape | null>(null);
  const shown = moving ?? shape;
  const isKnown = progress === 1 || hasFailed;
  // their dots would look like something to drag
  const past = useMemo(
    () => ways.filter(({ object }) => !isThere(object)),
    [ways],
  );

  useEffect(() => {
    if (!shape && isKnown) {
      onShape(
        kind === "line"
          ? { kind, places: placeLine(ways, aspect) }
          : { kind, places: placeArea(ways, aspect) },
      );
    }
  }, [shape, isKnown, kind, ways, aspect, onShape]);

  return (
    <div className="flex flex-col gap-3">
      <p className="text-pretty text-sm text-muted-foreground">
        {kind === "line" ? t("place.lineHint") : t("place.areaHint")}
      </p>
      <div
        className="relative aspect-[var(--aspect)] max-h-[60dvh] w-full"
        style={{ "--aspect": aspect } as CSSProperties}
      >
        <PictureFrame aspect={aspect}>
          <div
            ref={ref}
            className="pointer-events-auto absolute inset-0 overflow-hidden rounded-lg bg-neutral-900"
          >
            {hasPicture && (
              <img
                className="size-full object-fill"
                src={`${baseUrl}api/${name}/latest.webp?h=720&version=${hour}`}
                alt=""
                draggable={false}
                onError={() => setHasPicture(false)}
              />
            )}
            <div className="absolute inset-0 bg-black/40" />
            <WaysCanvas
              className="absolute inset-0 size-full opacity-60"
              ways={past}
              size={size}
            />
            {shown && size.width > 0 && (
              <ShapeEditor
                shape={shown}
                size={size}
                onChange={(shape, isDone) => {
                  setMoving(isDone ? null : shape);

                  if (isDone) {
                    onShape(shape);
                  }
                }}
              />
            )}
          </div>
        </PictureFrame>
      </div>
      {shown?.kind === "line" && (
        <Directions
          line={shown.places}
          aspect={aspect}
          direction={direction}
          onDirection={onDirection}
        />
      )}
    </div>
  );
}

type DirectionsProps = {
  line: Line;
  aspect: number;
  direction: Direction;
  onDirection: (direction: Direction) => void;
};

/** To which side of a line somebody has to go. */
function Directions({ line, aspect, direction, onDirection }: DirectionsProps) {
  const { t } = useTranslation(["views/messages"]);
  const directionText = useDirectionText();

  const toSide = (side: "left" | "right"): ChipOption<Direction> => {
    const angle = angleTo(side, line, aspect);
    return {
      value: side,
      text: t("place.to", { direction: directionText(angle) }),
      icon: <DirectionArrow angle={angle} />,
    };
  };

  return (
    <ToggleChips
      label={t("place.direction")}
      options={[
        { value: "any", text: t("place.bothWays") },
        toSide("left"),
        toSide("right"),
      ]}
      chosen={[direction]}
      onChange={([direction]) => onDirection(direction)}
      isSingle
    />
  );
}
