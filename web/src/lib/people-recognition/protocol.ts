/** What the page and the worker that describes people say to each other. */
import type { Box } from "@/lib/browser-detection/boxes";
import type { Picture } from "@/lib/browser-detection/detector";

/** Made by docker/main/build_people_models.py, the server adds what kind they are. */
export type PeopleModels = {
  /** Where the files are, below the address of all models for browsers. */
  finder: { file: string };
  face: { file: string };
  body: { file: string };
  /** Numbers can only be compared if they come from models of the same kind. */
  kind: string;
};

/**
 * What to find out about somebody: how their face looks and what they wear, only what they
 * wear, or both but only if their face can be seen. A glance only tells roughly what they
 * wear, but it's several times as fast.
 */
export type Part = "all" | "clothes" | "face" | "glance";

export type DescribeRequest = {
  models: PeopleModels;
  /** The address below which the files are. */
  baseUrl: string;
  picture: Picture;
  /** Where somebody is in it. */
  box: Box;
  /** Where people are in it, whether that includes them or not. */
  everybody: Box[];
  part: Part;
};

/** What somebody looks like. All places are shares of the whole picture. */
export type Description = {
  box: Box;
  /** Those of a glance can only be compared with those of other glances. */
  clothes: Float32Array | null;
  face: {
    numbers: Float32Array;
    /** In pixels. */
    width: number;
    /** How much can be seen of it. */
    detail: number;
    box: Box;
  } | null;
};

export type DescribeResponse = {
  description: Description;
  /** Milliseconds of work for the device. */
  runTime: number;
};
