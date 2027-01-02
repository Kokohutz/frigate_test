/** What the page and the worker that compares pictures say to each other. */
import type { Box } from "@/lib/browser-detection/boxes";

/** Made by docker/main/build_picture_model.py. */
export type PictureModel = {
  /** What it says can only be used together if it's of the same kind. */
  kind: string;
  /** Where the file is, below the address of all models for browsers. */
  file: string;
  /** Pictures are squares of so many pixels. */
  side: number;
  /** How much the difference between two words counts. */
  scale: number;
  /** What the model says about words for packages and bags, and about other ones. */
  packages: { numbers: string[]; numbers_of_others: string[] };
};

/** What the server wants to know, see frigate/parcels/package.py. */
export type Visit = {
  id: string;
  video: {
    codec: string;
    description: string;
    width: number;
    height: number;
  };
  /** How many bytes each picture from before and after has. */
  before: number[];
  after: number[];
  /** Where somebody could reach to. */
  areas: Box[];
  /** How high they are, as a share of the picture's height. */
  height: number;
};

/** A place where something else is than before, see frigate/parcels/answers.py. */
export type PackagePlace = {
  box: Box;
  /** How certain it is that there's a package or a bag, from 0 to 1. */
  before: number;
  after: number;
};

export type CompareRequest = {
  model: PictureModel;
  /** The address below which its file is. */
  baseUrl: string;
  /** Just as it has come from the server. */
  visit: ArrayBuffer;
};

export type CompareResponse = {
  /** Null if too little could be decoded. */
  places: PackagePlace[] | null;
  /** Milliseconds of work for the device. */
  runTime: number;
};
