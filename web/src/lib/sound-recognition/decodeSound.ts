/** Turns the sound of recordings into samples. Only pages can do that, not workers. */

/** One frame of silence, as AAC with its header. */
const SILENT_FRAME = [
  0xff, 0xf1, 0x60, 0x40, 0x01, 0x7f, 0xfc, 0x01, 0x18, 0x20, 0x07,
];

/**
 * @param data AAC, where each frame has its header
 * @param rate Samples per second to return
 * @returns All channels together, or null if this browser can't play it
 */
export async function decodeSound(
  data: Uint8Array,
  rate: number,
): Promise<Float32Array<ArrayBuffer> | null> {
  try {
    const context = new OfflineAudioContext(1, 1, rate);
    // the decoder keeps what it gets
    const sound = await context.decodeAudioData(data.slice().buffer);
    const samples = new Float32Array(sound.length);

    for (let channel = 0; channel < sound.numberOfChannels; channel++) {
      sound.getChannelData(channel).forEach((sample, index) => {
        samples[index] += sample / sound.numberOfChannels;
      });
    }

    return samples;
  } catch {
    return null;
  }
}

let canHear: Promise<boolean> | null = null;

/** Whether this browser can play the sound of recordings at all. */
export function canDecodeSound(): Promise<boolean> {
  const silence = Uint8Array.from(Array(8).fill(SILENT_FRAME).flat());
  return (canHear ??= decodeSound(silence, 16_000).then(
    (samples) => samples !== null,
  ));
}
