/**
 * Work that the server gives away, which this device does when it has time to spare.
 *
 * The server hands out one package after the other, with pictures just as they were
 * recorded. So this device decodes them as well.
 */
import axios from "axios";
import { FrameLooker } from "./frameLooker";
import { Codec, findCodecs } from "./keyframes";
import { Turns, TurnTaker } from "./turns";
import { waitFor } from "./waitFor";

/** In between other things, or as fast as it goes. */
export type Pace = "spare" | "full";

/** @template Reason Why there's nothing to do for this device */
export type WorkState<Reason extends string> =
  | { status: "off" }
  /** The model or the first package is on its way. */
  | { status: "loading" }
  | {
      status: "looking";
      /** How much gets done in a second, null as long as it's not known. */
      speed: number | null;
    }
  | { status: "idle"; reason: Reason }
  /** The server doesn't answer, but it will be asked again. */
  | { status: "failed" };

/** What this device can do. */
export type Ability = { kind: "gpu" | "cpu"; codecs: Codec[] };

/** Everything that looks at pictures. */
const pictureTurns = new Turns();

/**
 * The part of its time that the device may spend on all work of one kind together, also
 * of the connection's.
 */
const SPARE_SHARE = 0.25;
/** The page has to react quickly while somebody is looking at it. */
const FULL_SHARE = 0.75;
/** With live pictures, there's less to spare, but this much always is. */
const MAX_SHARE = 0.6;
const MIN_SHARE = 0.02;

/** How long until there may be something new to do. */
const IDLE_TIME = 120_000;
const MIN_RETRY_DELAY = 10_000;
const MAX_RETRY_DELAY = 600_000;
/** Other work has to wait for the answer as well. */
const REQUEST_TIMEOUT = 60_000;

export abstract class ServerWork<Reason extends string> implements TurnTaker {
  private state: WorkState<Reason> = { status: "off" };
  private readonly listeners = new Set<() => void>();

  private readonly requests = new Set<{ pace: Pace }>();
  private work: AbortController | null = null;
  private endRest = () => {};
  private endTurn = () => {};
  /** Whether the server counts on this device. */
  private isExpected = false;

  /** What was done since the pace has changed. */
  private progress = { since: 0, done: 0 };

  protected readonly looker = new FrameLooker(() => this.share);

  /** @param turns Shared by whatever must not go on at the same time */
  constructor(private readonly turns = pictureTurns) {
    window.addEventListener("pagehide", () => this.sayGoodbye());
  }

  /** The part of the last second that live pictures took from this work. */
  protected get workload(): number {
    return this.looker.workload;
  }

  /** Somebody wants this device to work, so it should get ready. */
  protected start(): void {
    this.looker.start();
  }

  protected stop(): void {
    this.looker.stop();
  }

  /** Wait until this device can work, and find out what it can do. */
  protected async waitUntilReady(signal: AbortSignal): Promise<Ability> {
    const kind = await this.looker.waitForDevice(signal);
    return { kind, codecs: await findCodecs() };
  }

  /**
   * Tell the server that this device has stopped. The page may be gone right after that.
   */
  protected leave(): void {}

  /** Ask the server for something to do. */
  protected abstract askForWork(ability: Ability): {
    url: string;
    body: Record<string, unknown>;
  };

  /**
   * Do what the server has sent, and tell it what has come out.
   *
   * @returns How much that was
   */
  protected abstract handle(
    message: ArrayBuffer,
    signal: AbortSignal,
  ): Promise<number>;

  /** How many milliseconds to wait until there may be something to do again. */
  protected idleTime(_: Reason): number {
    return IDLE_TIME;
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getState = (): WorkState<Reason> => this.state;

  /**
   * Work for the server from now on.
   *
   * @returns Ends it, unless somebody else wants it as well
   */
  request(pace: Pace): () => void {
    const request = { pace };
    this.requests.add(request);
    this.adjust();

    return () => {
      this.requests.delete(request);
      this.adjust();
    };
  }

  /** Ask the server again right now. */
  retry(): void {
    if (this.work) {
      this.setState({ status: "loading" });
      this.endRest();
    }
  }

  get isUrgent(): boolean {
    return [...this.requests].some(({ pace }) => pace === "full");
  }

  hurry(): void {
    this.endRest();
    this.looker.wake();
  }

  /** The part of its time that the device may spend on this at the moment. */
  private get share(): number {
    if (this.turns.isUrgent) {
      // browsers slow down everything that waits in pages that nobody sees
      return document.hidden ? 1 : FULL_SHARE;
    }

    return Math.max(
      MIN_SHARE,
      Math.min(SPARE_SHARE, MAX_SHARE - this.workload),
    );
  }

  private adjust(): void {
    this.progress = { since: performance.now(), done: 0 };

    if (this.requests.size === 0) {
      this.work?.abort();
      this.work = null;
      this.sayGoodbye();
      this.stop();
      this.setState({ status: "off" });
    } else if (this.work) {
      if (this.state.status === "looking") {
        this.report();
      }

      this.hurry();
      this.turns.update();
    } else {
      this.work = new AbortController();
      this.start();
      void this.run(this.work.signal);
    }
  }

  private sayGoodbye(): void {
    if (this.isExpected) {
      this.isExpected = false;
      this.leave();
    }
  }

  private setState(state: WorkState<Reason>): void {
    this.state = state;
    this.listeners.forEach((listener) => listener());
  }

  /** Do one package after the other. */
  private async run(signal: AbortSignal): Promise<void> {
    let retryDelay = MIN_RETRY_DELAY;

    while (!signal.aborted) {
      let rest: number;

      try {
        rest = await this.doNext(signal);
        retryDelay = MIN_RETRY_DELAY;
      } catch {
        if (signal.aborted) {
          return;
        }

        this.setState({ status: "failed" });
        rest = retryDelay;
        retryDelay = Math.min(MAX_RETRY_DELAY, retryDelay * 2);
      }

      await this.rest(rest, signal).catch(() => undefined);
    }
  }

  /** Returns how many milliseconds to wait until the next one. */
  private async doNext(signal: AbortSignal): Promise<number> {
    if (this.state.status === "off" || this.state.status === "failed") {
      this.setState({ status: "loading" });
    }

    const ability = await this.waitUntilReady(signal);
    this.endTurn = await this.turns.take(this, signal);

    try {
      let rest: number;

      do {
        rest = await this.doPackage(ability, signal);
        // whoever waits for this shouldn't wait for others in between
      } while (rest === 0 && this.isUrgent);

      return rest;
    } finally {
      this.endTurn();
    }
  }

  private async doPackage(
    ability: Ability,
    signal: AbortSignal,
  ): Promise<number> {
    const { url, body } = this.askForWork(ability);
    const start = performance.now();
    this.isExpected = true;
    const { data, headers } = await axios.post<ArrayBuffer>(url, body, {
      responseType: "arraybuffer",
      signal,
      timeout: REQUEST_TIMEOUT,
    });
    signal.throwIfAborted();
    const reason: Reason | undefined = headers["x-reason"];

    if (reason) {
      this.isExpected = false;
      this.setState({ status: "idle", reason });
      return this.idleTime(reason);
    }

    const end = performance.now();

    // the time before says nothing about the speed
    if (this.state.status !== "looking") {
      this.progress = { since: start, done: 0 };
    }

    this.report();
    const done = await this.handle(data, signal);
    signal.throwIfAborted();
    this.progress.done += done;
    this.report();

    if (!this.turns.isUrgent) {
      // others need the connection to the server, too
      const busy = end - start;
      const since = performance.now() - end;
      await this.rest(busy * (1 / SPARE_SHARE - 1) - since, signal);
    }

    return 0;
  }

  /**
   * Send the server what has come out.
   *
   * @returns Whether it could use that. Otherwise, it took so long that somebody else
   *   has got the work
   */
  protected async answer(
    url: string,
    body: Record<string, unknown>,
    signal: AbortSignal,
  ): Promise<boolean> {
    const { status } = await axios.post(url, body, {
      signal,
      timeout: REQUEST_TIMEOUT,
      validateStatus: (status) => status < 300 || status === 404,
    });
    return status !== 404;
  }

  /**
   * Leave some time for others.
   *
   * @param milliseconds How long the device was busy
   * @param longest How long to rest at most
   */
  protected async restAfter(
    milliseconds: number,
    signal: AbortSignal,
    longest = Infinity,
  ): Promise<void> {
    const rest = milliseconds * (1 / this.share - 1);
    await this.rest(Math.min(rest, longest), signal);
  }

  /** Let other work go first if somebody waits for that. Ask before every picture. */
  protected async letPass(signal: AbortSignal): Promise<void> {
    if (this.turns.mustLetPass(this)) {
      this.endTurn();
      this.endTurn = await this.turns.take(this, signal);
    }
  }

  private async rest(milliseconds: number, signal: AbortSignal): Promise<void> {
    // timers can take a minute in pages that nobody sees
    if (milliseconds <= 0) {
      return;
    }

    await waitFor<void>(signal, (resolve) => {
      const timer = window.setTimeout(resolve, milliseconds);
      this.endRest = () => {
        window.clearTimeout(timer);
        resolve();
      };
      return () => window.clearTimeout(timer);
    });
  }

  private report(): void {
    const { since, done } = this.progress;
    const seconds = (performance.now() - since) / 1000;
    this.setState({
      status: "looking",
      speed: done > 0 ? done / seconds : null,
    });
  }
}
