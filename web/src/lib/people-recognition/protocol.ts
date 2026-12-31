/** What the page and the worker that describes people say to each other. */
import type { Box } from "@/lib/browser-detection/boxes";
import type { Description } from "./portrait";

/** Made by docker/main/build_people_models.py, the server adds what kind they are. */
export type PeopleModels = {
  /** Where the files are, below the address of all models for browsers. */
  finder: { file: string };
  face: { file: string };
  body: { file: string };
  /** Numbers can only be compared if they come from models of the same kind. */
  kind: string;
};

export type DescribeRequest = {
  models: PeopleModels;
  /** The address below which the files are. */
  baseUrl: string;
  picture: VideoFrame | ImageBitmap;
  /** Where somebody is in it. */
  box: Box;
  /** Their clothes are of no interest if nobody can see their face. */
  needsFace: boolean;
};

export type DescribeResponse = {
  description: Description;
  /** Milliseconds of work for the device. */
  runTime: number;
};
