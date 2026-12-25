/** A soft sound of two notes that asks for a look at the screen. */

/** In hertz, and when each begins, in seconds. */
const NOTES = [
  { pitch: 659.3, start: 0 },
  { pitch: 987.8, start: 0.16 },
];
const LENGTH = 0.9;
const VOLUME = 0.25;

let context: AudioContext | null = null;

function getContext(): AudioContext {
  context ??= new AudioContext();
  return context;
}

/** Find out whether the browser lets the page make sounds. */
export async function canChime(): Promise<boolean> {
  const context = getContext();

  if (context.state !== "running") {
    // before somebody has touched the page, this never ends
    await Promise.race([
      context.resume().catch(() => undefined),
      new Promise((resolve) => setTimeout(resolve, 300)),
    ]);
  }

  return (context.state as AudioContextState) === "running";
}

export async function chime(): Promise<void> {
  if (!(await canChime())) {
    return;
  }

  const context = getContext();

  for (const { pitch, start } of NOTES) {
    const time = context.currentTime + start;
    const tone = new OscillatorNode(context, { frequency: pitch });
    const volume = new GainNode(context, { gain: 0 });
    // like a bell: there at once, and then slowly gone
    volume.gain.setValueAtTime(0, time);
    volume.gain.linearRampToValueAtTime(VOLUME, time + 0.01);
    volume.gain.exponentialRampToValueAtTime(0.001, time + LENGTH);
    tone.connect(volume).connect(context.destination);
    tone.start(time);
    tone.stop(time + LENGTH);
  }
}
