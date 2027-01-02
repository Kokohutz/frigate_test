/** What the page and the worker that reads license plates say to each other. */
import type { Box } from "@/lib/browser-detection/boxes";
import type { Picture } from "@/lib/browser-detection/detector";

/** Made by docker/main/build_plate_models.py. */
export type PlateModels = {
  /** What they read can only be put together if they are of the same kind. */
  kind: string;
  /** Where the files are, below the address of all models for browsers. */
  finder: { file: string; width: number; height: number };
  reader: {
    file: string;
    width: number;
    height: number;
    /** What it sees around a plate, as a share of its size. */
    margin: number;
  };
};

export type ReadRequest = {
  models: PlateModels;
  /** The address below which the files are. */
  baseUrl: string;
  picture: Picture;
  /** Where the vehicle is in it. */
  vehicle: Box;
  /** Where vehicles are in it, whether that includes this one or not. */
  everything: Box[];
};

/** What a picture says about a plate. */
export type PlateLook = {
  /** How likely each character is at each place, from 0 to 255. */
  shares: Uint8Array;
  /** How wide the plate is, in pixels of the picture. */
  width: number;
  /** The plate itself, as a file. */
  picture: Uint8Array;
};

export type ReadResponse = {
  /** Null if no plate can be seen, or if it's too small. */
  look: PlateLook | null;
  /** Milliseconds of work for the device. */
  runTime: number;
};
