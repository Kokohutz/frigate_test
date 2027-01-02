/** What the server and devices tell each other about visits. */
import type { Box } from "@/lib/browser-detection/boxes";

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
