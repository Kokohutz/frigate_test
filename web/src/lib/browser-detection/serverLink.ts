/**
 * Lends this device to the server, which has pictures of its own to look at. It
 * tracks and saves what is found there, just like what it finds itself.
 *
 * The other end is frigate/browser_detection/hub.py.
 */
import { browserName, osName } from "react-device-detect";
import { baseUrl } from "@/api/baseUrl";
import type { LibraryModelId } from "@/lib/model-library/protocol";
import { libraryRunner } from "@/lib/model-library/runner";
import { pageVersion } from "@/lib/pageVersion";
import { Detection, rounded } from "./boxes";
import { detectionEngine, DetectionSource } from "./engine";
import { DetectionDevice } from "./protocol";
import { FollowedObject, TrackedObject } from "./tracker";

/** A picture that waits to be looked at. */
type Task = {
  id: number;
  picture: Blob;
  minScore: number;
  /** When the server doesn't need the answer anymore. */
  expiresAt: number;
};

/** Everything that was tracked in a video lately. */
type Tracks = {
  /** Its number. */
  video: number;
  /** When each picture is shown there, and what was followed. */
  looks: [time: number, objects: FollowedObject[]][];
  /** A tiny copy of a picture from that time, and when it's shown. */
  copy: [time: number, pixels: Uint8Array] | null;
  /** The video isn't shown anymore. */
  isOver?: boolean;
};

export type ServerLinkState = {
  isConnected: boolean;
  /** How many pictures this device has looked at for the server. */
  answers: number;
};

const URL = `${baseUrl.replace(/^http/, "ws")}api/browser_detection/work`;

/**
 * The number of a picture, the milliseconds it's worth, the lowest score, and how long
 * the name of the model from the library is that comes next, if one of those has to look.
 */
const HEADER_LENGTH = 8;

const MIN_RETRY_DELAY = 2_000;
const MAX_RETRY_DELAY = 120_000;
/** A connection that lasted this long was a good one. */
const GOOD_CONNECTION = 30_000;

/** The most objects that the server takes in one answer, see hub.py. */
const MAX_FOUND = 100;
/** The server closes a connection with this if it didn't understand something. */
const NOT_UNDERSTOOD = 1008;
/** The most objects that the server takes at once from the live view. */
const MAX_SEEN = 20;
/** The same for one look, if it wants to know everything that is tracked there. */
const MAX_FOLLOWED = 50;

const REPORT_INTERVAL = 1000;

/** How much of the time of its GPU, or of one CPU core, this device gives away. */
const SHARE = { gpu: 0.35, cpu: 0.5 };
const PHONE_SHARE = 0.2;

/** Lets the overview tell which of the helping devices this one is. */
export const PAGE_ID = Math.random().toString(36).slice(2);

/** Exact enough for a time in seconds, and shorter. */
function inMilliseconds(seconds: number): number {
  return Math.round(seconds * 1000) / 1000;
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
  /** The cameras that could rest if this device tells everything that it tracks. */
  private restless: string[] = [];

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
      receive: ({ detections, runTime }) => this.answer(detections, runTime),
      miss: () => this.decline(),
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
          rounded(score),
          box.map(rounded),
          hasMoved,
        ]),
    });
  }

  /** Whether the server wants to know everything that is tracked on a camera. */
  wantsTracks(camera: string): boolean {
    return this.restless.includes(camera);
  }

  /** Tell the server everything that this device has tracked on a camera lately. */
  tellTracks(
    camera: string,
    { video, looks, copy, isOver = false }: Tracks,
  ): void {
    if (!this.wantsTracks(camera)) {
      return;
    }

    this.send({
      type: "tracked",
      camera,
      stream: video,
      looks: looks.map(([time, objects]) => [
        inMilliseconds(time),
        [...objects]
          .sort(
            (a, b) => Number(b.isSure) - Number(a.isSure) || b.score - a.score,
          )
          .slice(0, MAX_FOLLOWED)
          .map(({ boxId, label, score, box, hasMoved, isSure }) => [
            boxId,
            label,
            rounded(score),
            box.map(rounded),
            hasMoved,
            isSure,
          ]),
      ]),
      tiny_copy: copy && [
        inMilliseconds(copy[0]),
        btoa(String.fromCharCode(...copy[1])),
      ],
      is_over: isOver,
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
    socket.onclose = ({ code }) => {
      if (code === NOT_UNDERSTOOD) {
        // most likely because the server was updated since this page was opened
        void pageVersion.check();
      }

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
    this.restless = [];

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
      library: true,
      tracks: true,
    });
  }

  private receive(message: ArrayBuffer | string): void {
    if (typeof message === "string") {
      this.restless = JSON.parse(message).cameras;
      return;
    }

    const header = new DataView(message, 0, HEADER_LENGTH);
    const start = HEADER_LENGTH + header.getUint8(7);
    const task = {
      id: header.getUint32(0, true),
      picture: new Blob([message.slice(start)], { type: "image/jpeg" }),
      expiresAt: performance.now() + header.getUint16(4, true),
      minScore: header.getUint8(6) / 255,
    };

    if (start > HEADER_LENGTH) {
      const name = new TextDecoder().decode(
        message.slice(HEADER_LENGTH, start),
      );
      const [id, version] = name.split("@");
      void this.lookWith({ id, version }, task);
      return;
    }

    this.tasks.push(task);
    detectionEngine.wake();
  }

  /** Let a model from the library look, which runs next to the usual one. */
  private async lookWith(
    model: LibraryModelId,
    { id, picture, minScore }: Task,
  ): Promise<void> {
    const { socket } = this;
    const state = libraryRunner.stateOf(model);
    const answer = {
      type: "found",
      id,
      took: 0,
      objects: null as object[] | null,
      is_unfit: state === "unfit",
    };

    if (state === "unfit") {
      // the server asks again after a while
      libraryRunner.forgive(model);
    } else if (state !== "loading") {
      const look = libraryRunner.look({
        model,
        picture,
        minScore,
        useGpu: this.device?.kind === "gpu",
      });
      // nobody waits until it's downloaded
      const response = state === "ready" ? await look : null;

      if (response?.type === "found") {
        answer.took = Math.round(response.runTime * 10) / 10;
        answer.objects = response.findings
          .slice(0, MAX_FOUND)
          .map(({ number, score, box }) => [
            String(number),
            rounded(score),
            box.map(rounded),
          ]);
      }
    }

    if (this.socket === socket) {
      this.send(answer);
    }
  }

  private take(): Blob | null {
    this.current = this.tasks.shift() ?? null;

    while (this.current && this.current.expiresAt <= performance.now()) {
      this.decline();
      this.current = this.tasks.shift() ?? null;
    }

    return this.current?.picture ?? null;
  }

  /** Let the server go on without an answer, but know that this device is there. */
  private decline(): void {
    // the question may have gone with its connection while the engine was looking
    if (this.current) {
      this.send({ type: "found", id: this.current.id, took: 0, objects: null });
    }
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
      // the surest come first
      objects: detections
        .slice(0, MAX_FOUND)
        .map(({ label, score, box }) => [
          label,
          rounded(score),
          box.map(rounded),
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
