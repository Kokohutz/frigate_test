/** Decodes pictures from recordings with the browser's own video decoder. */

/** The kinds of video that cameras record, with a typical example of each. */
const CODECS = { avc1: "avc1.640028", hvc1: "hvc1.1.6.L123.90" };

export type Codec = keyof typeof CODECS;

async function canDecode(codec: string): Promise<boolean> {
  try {
    const { supported } = await VideoDecoder.isConfigSupported({ codec });
    return supported ?? false;
  } catch {
    // only pages with HTTPS and browsers that aren't too old have a decoder
    return false;
  }
}

let codecs: Promise<Codec[]> | null = null;

/** Which kinds of video this browser can decode. */
export function findCodecs(): Promise<Codec[]> {
  codecs ??= Promise.all(
    Object.entries(CODECS).map(async ([name, example]) =>
      (await canDecode(example)) ? [name as Codec] : [],
    ),
  ).then((found) => found.flat());
  return codecs;
}

/** Takes single pictures out of a video, each of which stands on its own. */
export class KeyframeDecoder {
  private decoder: VideoDecoder | null = null;
  private frame: VideoFrame | null = null;
  private count = 0;

  constructor(private readonly config: VideoDecoderConfig) {}

  /**
   * One after the other, since every open frame takes a lot of memory.
   *
   * @returns Null if the picture is damaged or the browser can't decode it
   */
  async decode(data: Uint8Array): Promise<VideoFrame | null> {
    try {
      this.decoder ??= this.open();
      this.decoder.decode(
        new EncodedVideoChunk({ type: "key", timestamp: this.count++, data }),
      );
      // without that, it would wait for the pictures that follow
      await this.decoder.flush();
    } catch {
      // the next picture needs a new one
      this.close();
      return null;
    }

    const { frame } = this;
    this.frame = null;
    return frame;
  }

  close(): void {
    if (this.decoder && this.decoder.state !== "closed") {
      this.decoder.close();
    }

    this.decoder = null;
    this.frame?.close();
    this.frame = null;
  }

  private open(): VideoDecoder {
    const decoder = new VideoDecoder({
      output: (frame) => {
        this.frame?.close();
        this.frame = frame;
      },
      // decode() gets to know about it as well
      error: () => undefined,
    });
    decoder.configure(this.config);
    return decoder;
  }
}
