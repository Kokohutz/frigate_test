/**
 * Listens to the cameras whose live video this page shows, also while it's muted. So it
 * only takes a moment until everybody knows what goes on there. There's more time to
 * listen closely once it's recorded.
 *
 * The other end is frigate/sounds/live.py.
 */
import axios from "axios";
import { decodeSound } from "./decodeSound";
import { findLoudness } from "./listen";
import { soundListener } from "./listener";
import type { LiveSound } from "./liveSound";
import type { Heard, SoundClasses, SoundLimits } from "./protocol";
import { Sounds, SoundNews } from "./soundNews";

/** What the server wants to know about a camera. */
type Wanted = {
  classes: SoundClasses;
  /** From which likelihood on it may be such a sound. */
  limits: SoundLimits;
  /** From which likelihood on it is one. */
  sure: SoundLimits;
  /** What sounds alike. */
  alike: Record<string, string>;
};

/**
 * Seconds of sound that the model gets. What it hears in the latest few seconds may be
 * something else. So that only counts if it's also in a longer piece.
 */
const SHORT_PIECE = 3;
const LONG_PIECE = 5;
const LONGEST_PIECE = 10;

/** Milliseconds from one time to the next. */
const INTERVAL = 1000;
/** It's so many times as long as the model takes, so that slow devices get a rest. */
const REST = 15;
/** Milliseconds until the next attempt after something has gone wrong. */
const RETRY_INTERVAL = 60_000;

/** dBFS. What's below that is only the noise of the microphone. */
const SILENCE = -70;

/**
 * Find out what can be heard right now.
 *
 * @param samples The latest sound
 * @param size How many of them are new, those at the end
 * @returns When it could be heard, in seconds since the first sample, and how many
 *   milliseconds the model has taken
 */
async function recognize(
  samples: Float32Array,
  size: number,
  { classes, limits }: Wanted,
): Promise<{ sounds: Heard["sounds"]; runTime: number }> {
  // the listener takes away what it gets
  const latest = await soundListener.listen(
    samples.slice(-size),
    classes,
    limits,
  );
  const labels = Object.keys(latest.heard.sounds);

  if (labels.length === 0) {
    return { sounds: {}, runTime: latest.runTime };
  }

  const all = await soundListener.listen(
    samples,
    classes,
    Object.fromEntries(labels.map((label) => [label, limits[label]])),
  );
  const sounds = Object.entries(all.heard.sounds).map(
    ([label, [likelihood, start, end]]) => [
      label,
      [Math.min(likelihood, latest.heard.sounds[label][0]), start, end],
    ],
  );
  return {
    sounds: Object.fromEntries(sounds),
    runTime: latest.runTime + all.runTime,
  };
}

/** Choose what it really is. If it may also be what sounds alike, neither is sure. */
function choose(
  sounds: Heard["sounds"],
  { sure, alike }: Wanted,
): Heard["sounds"] {
  return Object.fromEntries(
    Object.entries(sounds).filter(
      ([label, [likelihood]]) =>
        likelihood >= (sure[label] ?? Infinity) && !(alike[label] in sounds),
    ),
  );
}

/** Listens to one camera. */
class Ear {
  private isBusy = false;
  private listenedAt: number | null = null;
  private nextAt = -Infinity;
  private wanted: { rate: number; answer: Promise<Wanted> } | null = null;
  private readonly news = new SoundNews();

  constructor(private readonly camera: string) {}

  /** More sound has come in. */
  note(sound: LiveSound): void {
    const now = performance.now();

    if (this.isBusy || now < this.nextAt || sound.length < LONG_PIECE) {
      return;
    }

    // after a break, there's more that nobody has listened to
    const missed = (now - (this.listenedAt ?? now)) / 1000;
    const length = Math.min(LONGEST_PIECE, Math.max(SHORT_PIECE, missed));
    this.isBusy = true;
    this.listenedAt = now;
    void this.listen(sound, length, now)
      .then((runTime) => {
        this.nextAt = now + Math.max(INTERVAL, REST * runTime);
      })
      .catch(() => {
        // the server may want something else by then
        this.wanted = null;
        soundListener.forgetModel();
        this.nextAt = now + RETRY_INTERVAL;
      })
      .finally(() => {
        this.isBusy = false;
      });
  }

  /**
   * @param length How many seconds of the latest sound are new
   * @returns How many milliseconds the model has taken
   */
  private async listen(
    sound: LiveSound,
    length: number,
    now: number,
  ): Promise<number> {
    const { rate } = sound;
    const file = sound.latest(Math.max(LONG_PIECE, length));
    const model = await soundListener.getModel();
    const samples = file && (await decodeSound(file, model.rate));

    if (!samples) {
      throw new Error("This browser can't play it");
    }

    const sounds: Sounds = {};
    const loudness = findLoudness(samples, model.rate);
    let runTime = 0;

    if (loudness >= SILENCE) {
      const wanted = await this.getWanted(rate);
      const began = now - (1000 * samples.length) / model.rate;
      const size = Math.round(length * model.rate);
      const heard = await recognize(samples, size, wanted);
      runTime = heard.runTime;

      for (const [label, [likelihood, start, end]] of Object.entries(
        choose(heard.sounds, wanted),
      )) {
        sounds[label] = [likelihood, began + 1000 * start, began + 1000 * end];
      }
    }

    const news = this.news.note(sounds, now);

    if (news) {
      await this.tell(news, model.id, rate, loudness);
    }

    return runTime;
  }

  private async tell(
    news: Sounds,
    model: string,
    rate: number,
    loudness: number,
  ): Promise<void> {
    const now = performance.now();
    const sounds = Object.fromEntries(
      Object.entries(news).map(([label, [likelihood, start, end]]) => [
        label,
        [likelihood, (now - start) / 1000, (now - end) / 1000],
      ]),
    );
    await axios.post(`sounds/live/${this.camera}`, {
      model,
      rate,
      loudness,
      sounds,
    });
  }

  private getWanted(rate: number): Promise<Wanted> {
    if (this.wanted?.rate !== rate) {
      const answer = axios
        .get<Wanted>(`sounds/live/${this.camera}`, { params: { rate } })
        .then(({ data }) => data);
      this.wanted = { rate, answer };
    }

    return this.wanted.answer;
  }
}

class LiveListening {
  private readonly ears = new Map<string, Ear>();

  /** @param cameras Those that somebody wants to know something about */
  start(cameras: string[]): void {
    this.stop();
    cameras.forEach((camera) => this.ears.set(camera, new Ear(camera)));
  }

  stop(): void {
    this.ears.clear();
  }

  /**
   * More of a live video has come in.
   *
   * @param sound All of its sound
   */
  note(camera: string, sound: LiveSound): void {
    this.ears.get(camera)?.note(sound);
  }
}

export const liveListening = new LiveListening();
