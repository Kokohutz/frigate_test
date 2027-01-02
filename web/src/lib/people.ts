import type { KnownName } from "@/hooks/use-names";
import { hasPlate } from "./plates";

/** Who somebody is. One name can be a person and a cat. */
export type Who = Pick<KnownName, "label" | "name">;

const PERSON = "person";

/**
 * What somebody waits for who has a page open: names of people, license plates, or
 * pictures that words can find.
 */
export function awaitedAt(
  pathname: string,
  address: URLSearchParams,
): "people" | "plates" | "pictures" | null {
  if (pathname === "/explore") {
    const isSearching =
      address.has("query") || address.get("search_type") === "similarity";
    return isSearching ? "pictures" : null;
  }

  if (pathname !== "/people") {
    return null;
  }

  const isAboutPlates =
    readPlates(address) !== null || hasPlate(readPerson(address).label);
  return isAboutPlates ? "plates" : "people";
}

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

const PLATES = "plates";

/**
 * Link to the vehicles of which the license plate is known.
 *
 * @param search - Only those with plates that contain this
 */
export function linkToPlates(search = ""): string {
  return `/people?${PLATES}${search && `=${encodeURIComponent(search)}`}`;
}

/** @returns What to search for, or null if it isn't about plates */
export function readPlates(address: URLSearchParams): string | null {
  return address.get(PLATES);
}

/** What stands for one of the pictures of a group in the address. */
const GROUP = "same";

/**
 * Link to pictures that probably show the same person.
 *
 * @param who - Whose page it's on
 * @param id - Any of them, as there may be more of them soon
 */
export function linkToGroup(who: Who, id: string): string {
  const [path, query] = linkToPerson(who).split("?");
  const address = new URLSearchParams(query);
  address.set(GROUP, id);
  return `${path}?${address}`;
}

/** @returns One of the pictures of the group in the address */
export function readGroup(address: URLSearchParams): string | null {
  return address.get(GROUP);
}

/** It stands for those who got the name by themselves. */
const RECOGNIZED = "recognized";

/** Link to those who got somebody's name by themselves. */
export function linkToRecognized(who: Who): string {
  const [path, query] = linkToPerson(who).split("?");
  const address = new URLSearchParams(query);
  address.set("only", RECOGNIZED);
  return `${path}?${address}`;
}

/** @returns Whether it's only about those who got the name by themselves */
export function readIsRecognized(address: URLSearchParams): boolean {
  return address.has("name") && address.get("only") === RECOGNIZED;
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
