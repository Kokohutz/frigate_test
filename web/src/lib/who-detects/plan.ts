/** Who finds the objects, and what follows from the order they are in. */

export const SOURCES = ["device", "modal", "server"] as const;

export type Source = (typeof SOURCES)[number];

export const USUAL_ORDER: readonly Source[] = ["modal", "device", "server"];

export type Situation = {
  order: readonly Source[];
  /** Turned on, and nothing has shown that it doesn't work. */
  works: Record<Source, boolean>;
  modal: {
    /** Whether it helps when somebody watches, and when nobody does. */
    live: boolean;
    unwatched: boolean;
    /** Goes over recordings, many at once. */
    batches: boolean;
  };
  /** Whether devices go over recordings when somebody opens the app. */
  devicesLookBack: boolean;
};

/** Names a text that says what happens. */
export type Plan = {
  watched:
    | "nobody"
    | "device"
    | "modal"
    | "server"
    | "modalThenDevice"
    | "modalThenServer"
    | "deviceThenModal"
    | "deviceThenServer"
    | "modalThenBoth"
    | "deviceThenBoth";
  unwatched:
    | "nobody"
    | "later"
    | "batches"
    | "modal"
    | "modalThenServer"
    | "server"
    | "serverAndBatches";
};

/** The server can always do it, so whoever comes after it has nothing to do. */
function untilServer(sources: Source[]): Source[] {
  const index = sources.indexOf("server");
  return index < 0 ? sources : sources.slice(0, index + 1);
}

const capitalize = (text: string) => text[0].toUpperCase() + text.slice(1);

export function makePlan({
  order,
  works,
  modal,
  devicesLookBack,
}: Situation): Plan {
  const able = order.filter((source) => works[source]);
  const [first, second, third] = untilServer(
    able.filter((source) => source !== "modal" || modal.live),
  );
  const watched = !first
    ? "nobody"
    : !second
      ? first
      : `${first}Then${third ? "Both" : capitalize(second)}`;

  const [alone, next] = untilServer(
    able.filter((source) =>
      source === "modal" ? modal.unwatched : source === "server",
    ),
  );
  const hasBatches = works.modal && modal.batches;
  let unwatched: Plan["unwatched"];

  if (alone === "modal") {
    unwatched = next ? "modalThenServer" : "modal";
  } else if (alone === "server") {
    unwatched = hasBatches ? "serverAndBatches" : "server";
  } else if (hasBatches) {
    unwatched = "batches";
  } else {
    unwatched = works.device && devicesLookBack ? "later" : "nobody";
  }

  return { watched: watched as Plan["watched"], unwatched };
}

/** Put somebody in another place, and let the others move up or down. */
export function moveTo(
  order: readonly Source[],
  source: Source,
  index: number,
): Source[] {
  const others = order.filter((other) => other !== source);
  others.splice(Math.max(0, Math.min(others.length, index)), 0, source);
  return others;
}
