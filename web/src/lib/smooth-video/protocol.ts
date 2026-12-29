/** What the page and the worker that makes videos smooth say to each other. */
import { AccessFailure } from "@/lib/gpu/adapter";

export type MotionSize = {
  width: number;
  height: number;
  /** Evenly spread samples of the right answer to known pictures. */
  check: number[];
};

/** Made by docker/main/build_motion_model.py. */
export type MotionModel = {
  /** Changes whenever the model does. */
  id: string;
  /** Where the file is, below the address of the models. */
  file: string;
  /** The same model for GPUs that can calculate with half precision. */
  half_file: string;
  /** The sizes to which pictures can be shrunk, from fast to good. */
  sizes: MotionSize[];
};

export type StartRequest = {
  type: "start";
  model: MotionModel;
  /** The address that the model's files are relative to. */
  baseUrl: string;
  /** Where to draw. */
  canvas: OffscreenCanvas;
  /** The most pixels that are kept of a picture from side to side. */
  maxWidth: number;
  /** Take as little of the GPU as possible. */
  isCareful: boolean;
  /** Also use a GPU that is only simulated by the CPU, for tests. */
  allowSoftwareGpu: boolean;
};

export type SmoothRequest =
  | StartRequest
  | {
      type: "frame";
      /** Closed after use. */
      picture: VideoFrame | ImageBitmap;
      /** When it's shown, in seconds from the start of the video. */
      time: number;
      /** When the video showed it, in milliseconds since 1970. */
      shownAt: number;
    }
  /** How many times faster than usual the video plays. */
  | { type: "pace"; pace: number }
  /** The video goes on somewhere else, or stands still. */
  | { type: "reset" };

export type SmoothFailure =
  | AccessFailure
  /** The model could not be downloaded or started. */
  | "load"
  /** The device calculates wrong results. */
  | "wrong"
  /** The GPU was there, but is gone. */
  | "lost"
  /** The device can't keep up with the video. */
  | "too-slow";

export type SmoothProgress = {
  /** Pictures per second that the video has itself. */
  ownRate: number;
  /** Pictures that were drawn in the last second. */
  rate: number;
  /** Typical milliseconds that the GPU needs for two pictures of the video. */
  lookTime: number | null;
  /** How far the canvas is behind the video, in milliseconds of the video. */
  delay: number;
  /** Nothing has to be calculated while nothing moves. */
  isMoving: boolean;
};

export type SmoothResponse =
  | { type: "started" }
  /** The worker has got to a picture, so there's room for another one. */
  | { type: "taken" }
  /** Whether there's something on the canvas that belongs to the video now. */
  | { type: "showing"; isShowing: boolean }
  | ({ type: "progress" } & SmoothProgress)
  | { type: "failed"; failure: SmoothFailure; message: string };
