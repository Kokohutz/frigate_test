/**
 * Describes people in recordings when this device has time to spare. From that, the
 * server finds out who they are.
 *
 * The other end is frigate/people/.
 */
import { Box, WHOLE } from "@/lib/browser-detection/boxes";
import { KeyframeDecoder } from "@/lib/browser-detection/keyframes";
import { PAGE_ID } from "@/lib/browser-detection/serverLink";
import { Ability, ServerWork } from "@/lib/browser-detection/serverWork";
import { describer } from "./describer";
import { Description, pickPerson, Place } from "./portrait";

/** Why the server has nobody to describe for this device. */
export type PeopleIdleReason =
  | "off"
  | "done"
  /** It has only seen people of whom there's no picture left, but there are more. */
  | "later";

const LATER = 10_000;

/** Whoever is at the right place may look a bit unsure. */
const MIN_SCORE = 0.3;

type PackedPicture = {
  data: Uint8Array;
  /** Where to search for somebody, and where they should be. */
  look: Box | null;
  place: Place | null;
  /** Where they are for certain. */
  box: Box | null;
};

type Package = {
  id: string;
  /** Null if every browser can open the pictures. */
  video: VideoDecoderConfig | null;
  pictures: PackedPicture[];
};

type Header = {
  id: string;
  video: { codec: string; description: string } | null;
  pictures: (Omit<PackedPicture, "data"> & { size: number })[];
};

/** What the server wants to know about somebody in a picture. */
type PackedDescription = {
  clothes?: string;
  face?: { numbers: string; width: number };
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

/** All devices with a browser store numbers in the same order. */
function toBase64({ buffer }: Float32Array): string {
  return btoa(String.fromCharCode(...new Uint8Array(buffer as ArrayBuffer)));
}

function pack({ clothes, face }: Description): PackedDescription {
  return {
    ...(clothes && { clothes: toBase64(clothes) }),
    ...(face && {
      face: {
        numbers: toBase64(face.numbers),
        width: Math.round(face.width * 10) / 10,
      },
    }),
  };
}

class PeopleWork extends ServerWork<PeopleIdleReason> {
  protected askForWork({ codecs }: Ability) {
    return { url: "people/next", body: { page: PAGE_ID, codecs } };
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
    const picture = decoder
      ? await decoder.decode(data)
      : await createImageBitmap(new Blob([data as BlobPart])).catch(() => null);

    if (!picture) {
      return null;
    }

    try {
      signal.throwIfAborted();
      let person = box;

      if ("displayWidth" in picture && place) {
        const findings = await this.looker.lookAt(
          picture,
          [look ?? WHOLE],
          MIN_SCORE,
          signal,
        );

        if (!findings) {
          return null;
        }

        const { displayWidth: width, displayHeight: height } = picture;
        person = pickPerson(findings.flat(), place, width, height);
      }

      if (!person) {
        return {};
      }

      const { description, runTime } = await describer.describe(
        picture,
        person,
      );
      signal.throwIfAborted();
      await this.restAfter(runTime, signal);
      return pack(description);
    } finally {
      picture.close();
    }
  }
}

export const peopleWork = new PeopleWork();
