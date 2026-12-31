import type { Sighting } from "@/hooks/use-sightings";

/** How far the server has got with recognizing people. */
export type RecognitionState = {
  enabled: boolean;
  /** Whether this installation has the models for it. */
  available: boolean;
  name_by_face: boolean;
  /** How many of the latest people were looked at, and how many still wait. */
  done: number;
  waiting: number;
  /** The open pages that are looking at somebody. */
  active: string[];
  /** How many a GPU at Modal is looking at. */
  lent: number;
};

/** What somebody without a name has in common with somebody who has one. */
export type Likeness = "face" | "clothes";

/** Pictures that probably show the same person. */
export type Suggestion = {
  /** Who that may be, or null if nobody knows them. */
  name: string | null;
  by: Likeness[];
  sightings: Sighting[];
};

/** Who somebody without a name may be. */
export type Guess = {
  name: string;
  by: Likeness;
  /** How certain that is, from 0 to 1. */
  score: number;
};

/** How well somebody with a name is known. */
export type Acquaintance = {
  /** In how many pictures their face was seen well enough. */
  faces: number;
  /** In how many of those that somebody has named. */
  sightings: number;
};
