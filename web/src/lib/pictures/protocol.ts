/** What the page and the worker that looks at pictures say to each other. */
import type { PackagePlace } from "@/lib/package-recognition/protocol";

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

/** What it has to do. Packages are just as they have come from the server. */
export type Task =
  /** Find what has changed while somebody was there. */
  | { visit: ArrayBuffer }
  /** Tell what each of several pictures shows. */
  | { pictures: ArrayBuffer };

export type PictureRequest = Task & {
  model: PictureModel;
  /** The address below which its file is. */
  baseUrl: string;
};

export type PictureResponse<T> = {
  result: T;
  /** Milliseconds of work for the device. */
  runTime: number;
};

/** Null if too little could be decoded. */
export type Places = PackagePlace[] | null;
/** Signed bytes in Base64 for each picture, or null if it can't be opened. */
export type Meanings = (string | null)[];
