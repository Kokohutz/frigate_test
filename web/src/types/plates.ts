import type { Sighting } from "@/hooks/use-sightings";

/** How far the server has got with reading license plates. */
export type PlatesState = {
  /** Whether it's on at a camera. */
  enabled: boolean;
  /** Whether this installation has the models for it. */
  available: boolean;
  /** How many vehicles nobody has looked at yet. */
  waiting: number;
  /** The open pages that are reading plates. */
  active: string[];
  /** How many vehicles a GPU at Modal is looking at. */
  lent: number;
};

/** A vehicle with what its plate says. */
export type PlateSighting = Omit<Sighting, "score"> & {
  name: string | null;
  plate: string;
  /** Otherwise, somebody should have a look at it. */
  is_sure: boolean;
  /** How certain that is, from 0 to 1. */
  certainty: number | null;
  has_plate_picture: boolean;
};

/** Whose plate it is. */
export type KnownPlate = { plate: string; name: string };

/** A plate that comes by again and again, and nobody has said whose it is. */
export type RegularPlate = {
  plate: string;
  /** On how many days. */
  days: number;
  count: number;
  /** The last time. */
  latest: PlateSighting;
};
