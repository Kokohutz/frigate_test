/**
 * Tells what the small pictures of tracked objects show when this device has time to
 * spare. From then on, words can find them.
 *
 * The other end is frigate/pictures/.
 */
import { baseUrl } from "@/api/baseUrl";
import { detectionEngine } from "@/lib/browser-detection/engine";
import { openPackage } from "@/lib/browser-detection/package";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { Ability, ServerWork } from "@/lib/browser-detection/serverWork";
import type { Album } from "@/lib/pictures/describe";
import { pictureReader } from "@/lib/pictures/pictureReader";

/** Why the server has no pictures for this device. */
export type PicturesIdleReason = "off" | "done";

/** How long until there may be another picture. */
const SOON = 30_000;
/** There can be many, so a device that's busy should get on with them nevertheless. */
const LONGEST_REST = 10_000;

class PictureWork extends ServerWork<PicturesIdleReason> {
  /** It doesn't need the model for live pictures, but it takes time from them. */
  protected get workload(): number {
    return detectionEngine.workload;
  }

  protected start(): void {}

  protected stop(): void {
    pictureReader.stop(this);
  }

  protected async waitUntilReady(): Promise<Ability> {
    return { kind: "cpu", codecs: [] };
  }

  protected askForWork() {
    return { url: "picture_search/next", body: { page: PAGE_ID } };
  }

  /** Otherwise, others would be told for minutes that this device still helps. */
  protected leave(): void {
    // Axios only sends it a moment later, when the page may be gone
    void fetch(`${baseUrl}api/picture_search/leave`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-TOKEN": "1" },
      body: JSON.stringify({ page: PAGE_ID }),
      keepalive: true,
    }).catch(() => undefined);
  }

  protected idleTime(reason: PicturesIdleReason): number {
    return reason === "done" ? SOON : super.idleTime(reason);
  }

  /** Returns how many pictures it were. */
  protected async handle(
    message: ArrayBuffer,
    signal: AbortSignal,
  ): Promise<number> {
    const { id, pictures } = openPackage<Album>(message).header;
    const { kind } = await pictureReader.getModel();
    const { result, runTime } = await pictureReader.describe(this, message);
    signal.throwIfAborted();

    if (
      !(await this.answer(
        `picture_search/${id}/answer`,
        { page: PAGE_ID, kind, meanings: result },
        signal,
      ))
    ) {
      pictureReader.forgetModel();
    }

    await this.restAfter(runTime, signal, LONGEST_REST);
    return pictures.length;
  }
}

export const pictureWork = new PictureWork();
