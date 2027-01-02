/**
 * Compares pictures from before and after somebody was there when this device has time to
 * spare. From that, the server knows what was left or taken.
 *
 * The other end is frigate/parcels/.
 */
import { baseUrl } from "@/api/baseUrl";
import { detectionEngine } from "@/lib/browser-detection/engine";
import { findCodecs } from "@/lib/browser-detection/keyframes";
import { openPackage } from "@/lib/browser-detection/package";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { Ability, ServerWork } from "@/lib/browser-detection/serverWork";
import { pictureReader } from "@/lib/pictures/pictureReader";
import type { Visit } from "./protocol";

/** Why the server has no visit for this device. */
export type PackagesIdleReason =
  | "off"
  | "done"
  /** It has only seen some without recordings, but there are more. */
  | "later";

/** How long until there may be a visit. Somebody wants to know soon if it's gone. */
const LATER = 10_000;
const SOON = 30_000;
/** There aren't many visits, so a device that's busy doesn't have to wait for long. */
const LONGEST_REST = 10_000;

class PackageWork extends ServerWork<PackagesIdleReason> {
  /** It doesn't need the model for live pictures, but it takes time from them. */
  protected get workload(): number {
    return detectionEngine.workload;
  }

  protected start(): void {}

  protected stop(): void {
    pictureReader.stop(this);
  }

  protected async waitUntilReady(): Promise<Ability> {
    return { kind: "cpu", codecs: await findCodecs() };
  }

  protected askForWork({ codecs }: Ability) {
    return { url: "packages/next", body: { page: PAGE_ID, codecs } };
  }

  /** Otherwise, others would be told for minutes that this device still helps. */
  protected leave(): void {
    // Axios only sends it a moment later, when the page may be gone
    void fetch(`${baseUrl}api/packages/leave`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-TOKEN": "1" },
      body: JSON.stringify({ page: PAGE_ID }),
      keepalive: true,
    }).catch(() => undefined);
  }

  protected idleTime(reason: PackagesIdleReason): number {
    switch (reason) {
      case "off":
        return super.idleTime(reason);
      case "later":
        return LATER;
      case "done":
        return SOON;
    }
  }

  /** Returns how many visits it were, which is always a single one. */
  protected async handle(
    message: ArrayBuffer,
    signal: AbortSignal,
  ): Promise<number> {
    const { id } = openPackage<Visit>(message).header;
    const { kind } = await pictureReader.getModel();
    const { result, runTime } = await pictureReader.compare(this, message);
    signal.throwIfAborted();

    if (
      !(await this.answer(
        `packages/${id}/answer`,
        { page: PAGE_ID, models: kind, places: result },
        signal,
      ))
    ) {
      pictureReader.forgetModel();
    }

    await this.restAfter(runTime, signal, LONGEST_REST);
    return 1;
  }
}

export const packageWork = new PackageWork();
