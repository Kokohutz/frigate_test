import type { KnownName } from "@/hooks/use-names";

/** Who somebody is. One name can be a person and a cat. */
export type Who = Pick<KnownName, "label" | "name">;

const PERSON = "person";

/** Link to the pictures of somebody, or of all those without a name. */
export function linkToPerson(who: Who | null): string {
  if (!who?.name) {
    return "/people";
  }

  const { label, name } = who;
  return `/people?${new URLSearchParams({
    name,
    ...(label === PERSON ? {} : { label }),
  })}`;
}

/** @returns Somebody without a name if none is in the address */
export function readPerson(address: URLSearchParams): Who {
  const name = address.get("name") ?? "";
  return { label: (name && address.get("label")) || PERSON, name };
}

/** What's dragged are pictures of somebody, and nothing from another window. */
const DRAGGED = "application/x-sightings";

export function writeDragged(data: DataTransfer, ids: string[]): void {
  data.setData(DRAGGED, JSON.stringify(ids));
  data.effectAllowed = "link";
}

export function hasDragged(data: DataTransfer): boolean {
  return data.types.includes(DRAGGED);
}

export function readDragged(data: DataTransfer): string[] {
  const ids: unknown = JSON.parse(data.getData(DRAGGED) || "[]");
  return Array.isArray(ids) ? ids.map(String) : [];
}

/** The element of a sighting, to show something next to it. */
export function tileIdOf(id: string): string {
  return `sighting-${id}`;
}
