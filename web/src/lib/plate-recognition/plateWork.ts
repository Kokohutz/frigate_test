/**
 * Reads the plates of vehicles in recordings when this device has time to spare. The
 * server puts together what the pictures say.
 *
 * The other end is frigate/plates/.
 */
import { baseUrl } from "@/api/baseUrl";
import { Box, WHOLE } from "@/lib/browser-detection/boxes";
import { openPackage } from "@/lib/browser-detection/package";
import { cutOutOf } from "@/lib/browser-detection/passages";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { Ability, ServerWork } from "@/lib/browser-detection/serverWork";
import { pack } from "./packed";
import type { PlateLook } from "./protocol";
import { plateReader } from "./reader";
import { findVehicles, pickVehicle } from "./vehicles";

/** Why the server has no vehicle for this device. */
export type PlatesIdleReason =
  | "off"
  | "done"
  /** It has only seen some that can't be read, but there are more. */
  | "later";

const LATER = 10_000;
/** Whatever is at the right place may look a bit unsure, and so may others. */
const MIN_SCORE = 0.3;

type Look = {
  /** Which one of the pictures that belong together. */
  number: number;
  /** Where to search for the vehicle, and where the middle of its lower edge should be. */
  area: Box;
  place: [x: number, y: number];
};

type Header = {
  id: string;
  video: { codec: string; description: string };
  runs: { sizes: number[]; looks: Look[] }[];
};

/** Where a place of the whole picture is in a part of it. */
function inside(
  [x, y]: Look["place"],
  [left, top, right, bottom]: Box,
): Look["place"] {
  return [(x - left) / (right - left), (y - top) / (bottom - top)];
}

class PlateWork extends ServerWork<PlatesIdleReason> {
  protected askForWork({ codecs }: Ability) {
    return { url: "plates/next", body: { page: PAGE_ID, codecs } };
  }

  /** Otherwise, others would be told for minutes that this device still helps. */
  protected leave(): void {
    // Axios only sends it a moment later, when the page may be gone
    void fetch(`${baseUrl}api/plates/leave`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-TOKEN": "1" },
      body: JSON.stringify({ page: PAGE_ID }),
      keepalive: true,
    }).catch(() => undefined);
  }

  protected idleTime(reason: PlatesIdleReason): number {
    return reason === "later" ? LATER : super.idleTime(reason);
  }

  /** Returns how many vehicles it were, which is always a single one. */
  protected async handle(
    message: ArrayBuffer,
    signal: AbortSignal,
  ): Promise<number> {
    const { header, take } = openPackage<Header>(message);
    const { id, video, runs } = header;
    const config: VideoDecoderConfig = {
      codec: video.codec,
      description: Uint8Array.from(atob(video.description), (char) =>
        char.charCodeAt(0),
      ),
    };
    const { kind } = await plateReader.getModels();
    const found: PlateLook[] = [];
    let decoded = 0;

    for (const { sizes, looks } of runs) {
      const pictures = sizes.map(take);
      const areas = new Map(looks.map(({ number, area }) => [number, area]));
      const places = new Map(
        looks.map(({ number, area, place }) => [number, inside(place, area)]),
      );
      await this.letPass(signal);

      for await (const [number, part] of cutOutOf(
        config,
        pictures,
        areas,
        signal,
      )) {
        decoded++;
        const look = await this.lookAt(part, places.get(number)!, signal);

        if (look) {
          found.push(look);
        }

        await this.letPass(signal);
      }
    }

    const isUseful = await this.answer(
      `plates/${id}/answer`,
      {
        page: PAGE_ID,
        models: kind,
        // not being able to look isn't the same as seeing nothing
        plate: decoded > 0 ? pack(found) : null,
      },
      signal,
    );

    if (!isUseful) {
      plateReader.forgetModels();
    }

    return 1;
  }

  /** Returns null if the vehicle or its plate can't be seen. Closes the picture. */
  private async lookAt(
    picture: ImageBitmap,
    place: Look["place"],
    signal: AbortSignal,
  ): Promise<PlateLook | null> {
    try {
      const findings = await this.looker.lookAt(
        picture,
        [WHOLE],
        MIN_SCORE,
        signal,
      );
      const vehicles = findVehicles(findings?.flat() ?? []);
      const vehicle = pickVehicle(vehicles, place, picture);

      if (!vehicle) {
        return null;
      }

      const { look, runTime } = await plateReader.read(
        picture,
        vehicle,
        vehicles,
      );
      signal.throwIfAborted();
      await this.restAfter(runTime, signal);
      return look;
    } finally {
      picture.close();
    }
  }
}

export const plateWork = new PlateWork();
