/**
 * Lends this device to the server, which has pictures of its own to look at. It
 * tracks and saves what is found there, just like what it finds itself.
 *
 * The other end is frigate/browser_detection/hub.py.
 */
import { browserName, osName } from "react-device-detect";
import { baseUrl } from "@/api/baseUrl";
import { Detection } from "./boxes";
import { detectionEngine, DetectionSource } from "./engine";
import { DetectionDevice } from "./protocol";
import { TrackedObject } from "./tracker";

/** A picture that waits to be looked at. */
type Task = {
  id: number;
  picture: Blob;
  minScore: number;
  /** When the server doesn't need the answer anymore. */
  expiresAt: number;
};

export type ServerLinkState = {
  isConnected: boolean;
  /** How many pictures this device has looked at for the server. */
  answers: number;
};

const URL = `${baseUrl.replace(/^http/, "ws")}api/browser_detection/work`;

/** The number of a picture, the milliseconds it's worth, and the lowest score. */
const HEADER_LENGTH = 8;

const MIN_RETRY_DELAY = 2_000;
const MAX_RETRY_DELAY = 120_000;
/** A connection that lasted this long was a good one. */
const GOOD_CONNECTION = 30_000;

/** The most objects that the server takes at once. */
const MAX_SEEN = 20;

const REPORT_INTERVAL = 1000;

/** How much of the time of its GPU, or of one CPU core, this device gives away. */
const SHARE = { gpu: 0.35, cpu: 0.5 };
const PHONE_SHARE = 0.2;

/** Lets the overview tell which of the helping devices this one is. */
export const PAGE_ID = Math.random().toString(36).slice(2);

/** Short numbers from 0 to 1, as they make up most of a message. */
function share(value: number): number {
  return Math.round(Math.min(1, Math.max(0, value)) * 10_000) / 10_000;
}

class ServerLink {
  private state: ServerLinkState = { isConnected: false, answers: 0 };
  private readonly listeners = new Set<() => void>();

  private isStarted = false;
  private leaveEngine: (() => void) | null = null;
  private unsubscribe: (() => void) | null = null;

  private socket: WebSocket | null = null;
  private device: DetectionDevice | null = null;
  private openedAt = 0;
  private retryDelay = MIN_RETRY_DELAY;
  private retryTimer: number | undefined;
  private reportTimer: number | undefined;

  private tasks: Task[] = [];
  private current: Task | null = null;
  private answers = 0;

  private readonly source: DetectionSource;

  constructor() {
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const link = this;
    this.source = {
      kind: "server",
      interval: 0,
      get minScore() {
        return link.current?.minScore ?? 0;
      },
      take: async () => this.take(),
      receive: (detections, _, runTime) => this.answer(detections, runTime),
    };
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getState = (): ServerLinkState => this.state;

  /** Look at pictures for the server from now on. */
  start(): void {
    if (this.isStarted) {
      return;
    }

    this.isStarted = true;
    this.leaveEngine = detectionEngine.add(this.source);
    this.unsubscribe = detectionEngine.subscribe(this.followEngine);
    this.followEngine();
  }

  stop(): void {
    this.isStarted = false;
    this.unsubscribe?.();
    this.leaveEngine?.();
    this.disconnect();
  }

  /** Tell the server what this device sees in the live view of a camera. */
  report(camera: string, objects: TrackedObject[]): void {
    if (this.socket?.readyState !== WebSocket.OPEN || objects.length === 0) {
      return;
    }

    this.send({
      type: "seen",
      camera,
      objects: [...objects]
        // what the server has missed is the most interesting
        .sort(
          (a, b) =>
            Number(a.eventId !== null) - Number(b.eventId !== null) ||
            b.score - a.score,
        )
        .slice(0, MAX_SEEN)
        .map(({ id, label, score, box, hasMoved }) => [
          id,
          label,
          share(score),
          box.map(share),
          hasMoved,
        ]),
    });
  }

  /** There's only something to offer while the engine is running. */
  private readonly followEngine = () => {
    const engine = detectionEngine.getState();
    const device = engine.status === "running" ? engine.device : null;

    if (device === this.device) {
      return;
    }

    this.device = device;

    if (!device) {
      this.disconnect();
    } else if (this.socket?.readyState === WebSocket.OPEN) {
      this.introduce();
    } else if (!this.socket) {
      this.connect();
    }
  };

  private connect(): void {
    window.clearTimeout(this.retryTimer);
    const socket = new WebSocket(URL);
    socket.binaryType = "arraybuffer";
    this.socket = socket;

    socket.onopen = () => {
      this.openedAt = performance.now();
      this.introduce();
      this.reportTimer = window.setInterval(
        () => this.updateState(),
        REPORT_INTERVAL,
      );
      this.updateState();
    };
    socket.onmessage = ({ data }) => this.receive(data);
    socket.onclose = () => {
      if (this.socket !== socket) {
        return;
      }

      const wasGood =
        this.state.isConnected &&
        performance.now() - this.openedAt > GOOD_CONNECTION;
      this.retryDelay = wasGood
        ? MIN_RETRY_DELAY
        : Math.min(MAX_RETRY_DELAY, this.retryDelay * 2);
      this.disconnect();

      if (this.isStarted && this.device) {
        this.retryTimer = window.setTimeout(
          () => this.connect(),
          this.retryDelay,
        );
      }
    };
  }

  private disconnect(): void {
    const { socket } = this;
    this.socket = null;
    this.tasks = [];
    this.current = null;

    if (!this.isStarted) {
      this.device = null;
    }

    window.clearTimeout(this.retryTimer);
    window.clearInterval(this.reportTimer);
    socket?.close();
    this.updateState();
  }

  private introduce(): void {
    this.send({
      type: "hello",
      kind: this.device!.kind,
      vendor: this.device!.vendor,
      browser: browserName,
      system: osName,
      page: PAGE_ID,
      share: window.matchMedia("(pointer: coarse)").matches
        ? PHONE_SHARE
        : SHARE[this.device!.kind],
    });
  }

  private receive(message: ArrayBuffer): void {
    const header = new DataView(message, 0, HEADER_LENGTH);
    this.tasks.push({
      id: header.getUint32(0, true),
      picture: new Blob([message.slice(HEADER_LENGTH)], { type: "image/jpeg" }),
      expiresAt: performance.now() + header.getUint16(4, true),
      minScore: header.getUint8(6) / 255,
    });
    detectionEngine.wake();
  }

  private take(): Blob | null {
    this.current = this.tasks.shift() ?? null;

    while (this.current && this.current.expiresAt <= performance.now()) {
      // no need to look, but the server wants to know that this device is still there
      this.send({ type: "found", id: this.current.id, took: 0, objects: null });
      this.current = this.tasks.shift() ?? null;
    }

    return this.current?.picture ?? null;
  }

  private answer(detections: Detection[], runTime: number): void {
    if (!this.current) {
      return;
    }

    this.answers++;
    this.send({
      type: "found",
      id: this.current.id,
      took: Math.round(runTime * 10) / 10,
      objects: detections.map(({ label, score, box }) => [
        label,
        share(score),
        box.map(share),
      ]),
    });
  }

  private send(message: object): void {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(message));
    }
  }

  private updateState(): void {
    const isConnected = this.socket?.readyState === WebSocket.OPEN;

    if (
      isConnected !== this.state.isConnected ||
      this.answers !== this.state.answers
    ) {
      this.state = { isConnected, answers: this.answers };
      this.listeners.forEach((listener) => listener());
    }
  }
}

export const serverLink = new ServerLink();
