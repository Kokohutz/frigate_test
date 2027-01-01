/**
 * Shows a video with more pictures per second than it has.
 *
 * A worker calculates the pictures in between on the GPU of this device, and draws
 * them on a canvas that lies on the video. The video itself plays on below, so it can
 * be shown again at any time.
 */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { watchPictures } from "@/lib/browser-detection/pictures";
import { GpuTrouble } from "@/lib/gpu/trouble";
import { calmDownSmooth, isSmoothCareful, smoothWatch } from "./preference";
import {
  MotionModel,
  SmoothFailure,
  SmoothProgress,
  SmoothRequest,
  SmoothResponse,
} from "./protocol";

export type SmoothState =
  /** No video on this page is made smooth. */
  | { status: "idle" }
  | { status: "loading" }
  /** Ready, but the video stands still or is about to go on. */
  | { status: "waiting" }
  | ({ status: "running" } & SmoothProgress)
  | { status: "failed"; failure: SmoothFailure; message: string };

/** Pictures on their way to the worker. It doesn't get to them while it starts. */
const MAX_UNTAKEN = 2;

/** Nobody sees more than that, and large ones fill the memory of the GPU. */
const MAX_WIDTH = 2560;
const SMALL_MAX_WIDTH = 1280;

/** For tests on machines without a GPU, which the browser then simulates. */
const SOFTWARE_GPU_KEY = "smooth-video-software-gpu";

let state: SmoothState = { status: "idle" };
const listeners = new Set<() => void>();

/** Like everything about the one video that is made smooth at a time. */
export const getSmoothState = (): SmoothState => state;

/** How far behind the video its picture on screen is, in milliseconds of the video. */
export const getSmoothDelay = (): number =>
  state.status === "running" ? state.delay : 0;

export function subscribeSmoothState(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** What lies on a video right now, as it's made smooth. */
let shown: { video: HTMLVideoElement; canvas: HTMLCanvasElement } | null = null;

/** What's on screen instead of the picture of a video, null if nothing is. */
export const getSmoothPicture = (
  video: HTMLVideoElement,
): HTMLCanvasElement | null => (shown?.video === video ? shown.canvas : null);

function setState(next: SmoothState): void {
  state = next;
  listeners.forEach((listener) => listener());
}

/** What everybody needs to know before they turn it on. */
export function canSmooth(): boolean {
  return "gpu" in navigator && "OffscreenCanvas" in window;
}

/** What's wrong if it can't. */
export const NO_WEBGPU: GpuTrouble = {
  reason: "no-webgpu",
  message: "navigator.gpu or OffscreenCanvas doesn't exist",
};

export class SmoothVideo {
  private readonly canvas = document.createElement("canvas");
  private readonly worker = new Worker(
    new URL("./smoothVideo.worker.ts", import.meta.url),
    { type: "module" },
  );
  private readonly stopListening = new AbortController();
  private stopWatching: (() => void) | null = null;
  private isShowing = false;
  private isClosed = false;
  private lastTime = -1;
  private untaken = 0;

  /** @param holder Lies exactly on the picture of the video */
  constructor(
    private readonly video: HTMLVideoElement,
    holder: HTMLElement,
  ) {
    this.canvas.className = "size-full";
    this.canvas.dataset.testid = "smooth-video";
    this.canvas.style.visibility = "hidden";
    holder.append(this.canvas);

    this.worker.onmessage = ({ data }: MessageEvent<SmoothResponse>) =>
      this.receive(data);
    this.worker.onerror = ({ message }) =>
      this.receive({ type: "failed", failure: "load", message });

    setState({ status: "loading" });
    smoothWatch.start(this);
    void this.start();
  }

  close(): void {
    this.isClosed = true;
    smoothWatch.stop(this);
    this.worker.terminate();
    this.stopListening.abort();
    this.stopWatching?.();
    this.canvas.remove();
    shown = null;
    setState({ status: "idle" });
  }

  private send(request: SmoothRequest, transfer: Transferable[] = []): void {
    this.worker.postMessage(request, transfer);
  }

  private async start(): Promise<void> {
    let model: MotionModel;

    try {
      ({ data: model } = await axios.get<MotionModel>("smooth_video/model"));
    } catch (error) {
      this.receive({ type: "failed", failure: "load", message: String(error) });
      return;
    }

    if (this.isClosed) {
      return;
    }

    const isCareful = isSmoothCareful();
    const isSmall = isCareful || window.matchMedia("(pointer: coarse)").matches;
    const canvas = this.canvas.transferControlToOffscreen();
    this.send(
      {
        type: "start",
        model,
        baseUrl: new URL(`${baseUrl}browser_models/`, window.location.href)
          .href,
        canvas,
        maxWidth: isSmall ? SMALL_MAX_WIDTH : MAX_WIDTH,
        isCareful,
        allowSoftwareGpu: localStorage.getItem(SOFTWARE_GPU_KEY) === "true",
      },
      [canvas],
    );
  }

  private receive(response: SmoothResponse): void {
    if (this.isClosed) {
      return;
    }

    switch (response.type) {
      case "started":
        this.follow();
        setState({ status: "waiting" });
        break;
      case "taken":
        this.untaken--;
        break;
      case "showing":
        this.isShowing = response.isShowing;
        this.update();
        break;
      case "progress": {
        const { type: _type, ...progress } = response;

        if (this.isShowing) {
          setState({ status: "running", ...progress });
        }
        break;
      }
      case "failed":
        this.isShowing = false;
        smoothWatch.stop(this);
        this.stopWatching?.();
        this.stopWatching = null;
        this.worker.terminate();
        this.update();
        setState({
          status: "failed",
          failure: response.failure,
          message: response.message,
        });

        // it would only happen again with the next video
        if (response.failure === "lost") {
          calmDownSmooth();
        }
    }
  }

  /** Whoever stops the video wants to see exactly that picture of the camera. */
  private get isStill(): boolean {
    return this.video.paused || this.video.seeking;
  }

  private update(): void {
    const { video, canvas } = this;
    const isVisible = this.isShowing && !this.isStill;
    canvas.style.visibility = isVisible ? "visible" : "hidden";
    shown = isVisible ? { video, canvas } : null;

    if (!isVisible && state.status === "running") {
      setState({ status: "waiting" });
    }
  }

  private follow(): void {
    const { video } = this;
    const { signal } = this.stopListening;

    for (const event of ["pause", "seeking", "emptied"]) {
      video.addEventListener(event, () => this.reset(), { signal });
    }

    for (const event of ["ratechange", "play"]) {
      video.addEventListener(event, () => this.sendPace(), { signal });
    }

    this.sendPace();
    this.stopWatching = watchPictures(video, (time) => void this.pass(time));
  }

  private sendPace(): void {
    this.send({ type: "pace", pace: this.video.playbackRate });
  }

  private reset(): void {
    this.lastTime = -1;
    this.send({ type: "reset" });
    this.update();
  }

  /** Hand the picture that the video shows now to the worker. */
  private async pass(time: number): Promise<void> {
    const { video } = this;

    if (
      this.isStill ||
      this.untaken >= MAX_UNTAKEN ||
      time === this.lastTime ||
      video.videoWidth === 0
    ) {
      return;
    }

    this.lastTime = time;
    const shownAt = performance.timeOrigin + performance.now();
    let picture: VideoFrame | ImageBitmap;

    try {
      picture =
        "VideoFrame" in window
          ? new VideoFrame(video)
          : await createImageBitmap(video);
    } catch {
      // the next one comes soon
      return;
    }

    // the video may have gone somewhere else meanwhile
    if (this.isClosed || this.lastTime !== time) {
      picture.close();
      return;
    }

    this.untaken++;
    this.send({ type: "frame", picture, time, shownAt }, [picture]);
  }
}
