/** What the page and the worker for models from the library say to each other. */
import type { LibraryFinding } from "./decode";

export type LibraryModelId = {
  id: string;
  /** Changes whenever its file does. */
  version: string;
};

export type LookRequest = {
  number: number;
  model: LibraryModelId;
  /** The address below which the files of all models are. */
  baseUrl: string;
  /** Whether to try the GPU before the CPU. */
  useGpu: boolean;
  /** Also use a GPU that is only simulated by the CPU, for tests. */
  allowSoftwareGpu: boolean;
  /** The largest file that this device should have to deal with, in bytes. */
  maxSize: number;
  /** A JPEG or the like. */
  picture: Blob;
  minScore: number;
};

export type LookResponse =
  | {
      type: "found";
      number: number;
      findings: LibraryFinding[];
      /** Milliseconds of work for the device. */
      runTime: number;
      device: "gpu" | "cpu";
    }
  /** The device can't run this model. */
  | { type: "unfit"; number: number; message: string }
  /** The picture couldn't be looked at, but others may work. */
  | { type: "failed"; number: number; message: string };
