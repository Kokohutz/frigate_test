/**
 * Describes people in recordings when this device has time to spare. From that, the
 * server finds out who they are.
 *
 * The other end is frigate/people/.
 */
import { baseUrl } from "@/api/baseUrl";
import { Box, WHOLE } from "@/lib/browser-detection/boxes";
import { Picture, pictureSize } from "@/lib/browser-detection/detector";
import { KeyframeDecoder } from "@/lib/browser-detection/keyframes";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { Ability, ServerWork } from "@/lib/browser-detection/serverWork";
import { describer } from "./describer";
import { pack, PackedDescription } from "./packed";
import { pickPerson, Place } from "./portrait";
import type { Part } from "./protocol";

/** Why the server has nobody to describe for this device. */
export type PeopleIdleReason =
  | "off"
  | "done"
  /** It has only seen people of whom there's no picture left, but there are more. */
  | "later";

const LATER = 10_000;

const LABEL = "person";
/** Whoever is at the right place may look a bit unsure, and so may others. */
const MIN_SCORE = 0.3;

type PackedPicture = {
  data: Uint8Array;
  /** In a keyframe: where to search for somebody, and where they should be. */
  look: Box | null;
  place: Place | null;
  /** In the picture that was saved of them: where they are for certain. */
  box: Box | null;
};

type Package = {
  id: string;
  /** What the keyframes are from, null if there are none. */
  video: VideoDecoderConfig | null;
  pictures: PackedPicture[];
};

type Header = {
  id: string;
  video: { codec: string; description: string } | null;
  pictures: (Omit<PackedPicture, "data"> & { size: number })[];
};

function unpack(message: ArrayBuffer): Package {
  const length = new DataView(message).getUint32(0, true);
  const { id, video, pictures } = JSON.parse(
    new TextDecoder().decode(new Uint8Array(message, 4, length)),
  ) as Header;
  let start = 4 + length;

  return {
    id,
    video: video && {
      codec: video.codec,
      description: Uint8Array.from(atob(video.description), (char) =>
        char.charCodeAt(0),
      ),
      optimizeForLatency: true,
    },
    pictures: pictures.map(({ size, ...picture }) => {
      const data = new Uint8Array(message, start, size);
      start += size;
      return { ...picture, data };
    }),
  };
}

class PeopleWork extends ServerWork<PeopleIdleReason> {
  protected askForWork({ codecs }: Ability) {
    return { url: "people/next", body: { page: PAGE_ID, codecs } };
  }

  /** Otherwise, others would be told for minutes that this device still helps. */
  protected leave(): void {
    // Axios only sends it a moment later, when the page may be gone
    void fetch(`${baseUrl}api/people/leave`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-TOKEN": "1" },
      body: JSON.stringify({ page: PAGE_ID }),
      keepalive: true,
    }).catch(() => undefined);
  }

  protected idleTime(reason: PeopleIdleReason): number {
    return reason === "later" ? LATER : super.idleTime(reason);
  }

  /** Returns how many people it were, which is always a single one. */
  protected async handle(
    message: ArrayBuffer,
    signal: AbortSignal,
  ): Promise<number> {
    const { id, video, pictures } = unpack(message);
    const { kind } = await describer.getModels();
    const decoder = video && new KeyframeDecoder(video);
    const descriptions: (PackedDescription | null)[] = [];

    try {
      for (const picture of pictures) {
        await this.letPass(signal);
        descriptions.push(await this.lookAt(picture, decoder, signal));
      }
    } finally {
      decoder?.close();
    }

    const isUseful = await this.answer(
      `people/${id}/description`,
      { page: PAGE_ID, models: kind, pictures: descriptions },
      signal,
    );

    if (!isUseful) {
      describer.forgetModels();
    }

    return 1;
  }

  /** Returns null if the picture can't be opened or looked at. */
  private async lookAt(
    { data, look, place, box }: PackedPicture,
    decoder: KeyframeDecoder | null,
    signal: AbortSignal,
  ): Promise<PackedDescription | null> {
    const picture = box
      ? await createImageBitmap(new Blob([data as BlobPart])).catch(() => null)
      : ((await decoder?.decode(data)) ?? null);

    if (!picture) {
      return null;
    }

    try {
      signal.throwIfAborted();

      if (box && decoder) {
        // it only tells whom to look at in the keyframes
        return await this.describe(picture, box, [], "clothes", signal);
      }

      // even if it's certain where they are, others next to them count as well
      const findings = await this.looker.lookAt(
        picture,
        [look ?? WHOLE],
        MIN_SCORE,
        signal,
      );

      if (!findings) {
        return null;
      }

      const people = findings.flat().filter(({ label }) => label === LABEL);
      const { width, height } = pictureSize(picture);
      const person = box ?? (place && pickPerson(people, place, width, height));

      if (!person) {
        return {};
      }

      const everybody = people.map((somebody) => somebody.box);
      return await this.describe(picture, person, everybody, "all", signal);
    } finally {
      picture.close();
    }
  }

  private async describe(
    picture: Picture,
    person: Box,
    everybody: Box[],
    part: Part,
    signal: AbortSignal,
  ): Promise<PackedDescription> {
    const { description, runTime } = await describer.describe(
      picture,
      person,
      everybody,
      part,
    );
    signal.throwIfAborted();
    await this.restAfter(runTime, signal);
    return pack(description);
  }
}

export const peopleWork = new PeopleWork();
