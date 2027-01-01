/**
 * Listens to recordings when this device has time to spare, and tells the server what can
 * be heard.
 *
 * The other end is frigate/sounds/.
 */
import { baseUrl } from "@/api/baseUrl";
import { openPackage } from "@/lib/browser-detection/package";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { Ability, ServerWork } from "@/lib/browser-detection/serverWork";
import { Turns } from "@/lib/browser-detection/turns";
import { waitFor } from "@/lib/browser-detection/waitFor";
import { canDecodeSound, decodeSound } from "./decodeSound";
import { soundListener } from "./listener";
import type { Heard, SoundClasses, SoundLimits } from "./protocol";

/** Why the server has nothing to listen to for this device. */
export type SoundIdleReason = "off" | "done";

/** Every camera has something new after ten seconds. */
const NEXT = 10_000;
const NEXT_BRIEF = 30_000;

type Header = {
  id: string;
  classes: SoundClasses;
  recordings: { size: number; limits: SoundLimits }[];
};

class SoundWork extends ServerWork<SoundIdleReason> {
  /** Whether to take only what was recorded a moment ago, and of that what's remarkable. */
  isBrief = false;

  // a recording takes a tenth of a second in a thread of its own, so this doesn't have to
  // wait for anything that looks at pictures
  constructor() {
    super(new Turns());
  }

  protected get workload(): number {
    return 0;
  }

  // it doesn't need the model for pictures
  protected start(): void {}
  protected stop(): void {}

  protected async waitUntilReady(signal: AbortSignal): Promise<Ability> {
    if (!(await canDecodeSound())) {
      // others have to do that
      await waitFor<void>(signal, () => () => {});
    }

    return { kind: "cpu", codecs: [] };
  }

  protected askForWork() {
    return { url: "sounds/next", body: { page: PAGE_ID, brief: this.isBrief } };
  }

  /** Otherwise, others would be told for a while that this device still helps. */
  protected leave(): void {
    // Axios only sends it a moment later, when the page may be gone
    void fetch(`${baseUrl}api/sounds/leave`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-TOKEN": "1" },
      body: JSON.stringify({ page: PAGE_ID }),
      keepalive: true,
    }).catch(() => undefined);
  }

  protected idleTime(reason: SoundIdleReason): number {
    if (reason === "off") {
      return super.idleTime(reason);
    }

    return this.isBrief ? NEXT_BRIEF : NEXT;
  }

  /** Returns how many recordings it were. */
  protected async handle(
    message: ArrayBuffer,
    signal: AbortSignal,
  ): Promise<number> {
    const { header, take } = openPackage<Header>(message);
    const { id, rate } = await soundListener.getModel();
    const answers: (Heard | null)[] = [];

    for (const { size, limits } of header.recordings) {
      await this.letPass(signal);
      const samples = await decodeSound(take(size), rate);
      signal.throwIfAborted();

      if (!samples) {
        answers.push(null);
        continue;
      }

      const { heard, runTime } = await soundListener.listen(
        samples,
        header.classes,
        limits,
      );
      signal.throwIfAborted();
      answers.push(heard);
      await this.restAfter(runTime, signal);
    }

    const isUseful = await this.answer(
      `sounds/${header.id}`,
      { page: PAGE_ID, model: id, recordings: answers },
      signal,
    );

    if (!isUseful) {
      soundListener.forgetModel();
    }

    return answers.length;
  }
}

export const soundWork = new SoundWork();
