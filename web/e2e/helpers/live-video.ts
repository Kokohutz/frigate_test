/**
 * A live video that the browser puts together itself, piece by piece (MSE).
 *
 * The server is a stand-in that plays a short clip. It says when a connection comes, and
 * sends only what a test wants.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Page, WebSocketRoute } from "@playwright/test";
import { addSound, makeSecond, SOUND_CODEC, SOUND_TRACKS } from "./live-sound";

const CLIP = readFileSync(
  resolve(
    fileURLToPath(import.meta.url),
    "../../fixtures/mock-data/recording.mp4",
  ),
);
/** What the clip begins with, and then its pieces of one second each. */
const [HEADER, ...PIECES] = split(CLIP);

/** Cut a clip in front of each of its pieces. */
function split(clip: Buffer): Buffer[] {
  const cuts = [0];

  for (let at = 0; at < clip.length; at += clip.readUInt32BE(at)) {
    const type = clip.toString("latin1", at + 4, at + 8);

    if (type === "moof" || type === "mfra") {
      cuts.push(at);
    }
  }

  // the last one is only a table of contents
  return cuts.slice(0, -1).map((cut, i) => clip.subarray(cut, cuts[i + 1]));
}

/** The page has asked for the video. */
export class VideoConnection {
  isOpen = true;
  private next = 0;

  /** @param loudness Of its sound, up to 1. Without it, there's no sound */
  constructor(
    private readonly socket: WebSocketRoute,
    codecs: string,
    private readonly loudness?: number,
  ) {
    const hasSound = loudness !== undefined;
    const all = hasSound ? `${codecs},${SOUND_CODEC}` : codecs;
    const value = `video/mp4; codecs="${all}"`;
    socket.send(JSON.stringify({ type: "mse", value }));
    socket.send(hasSound ? addSound(HEADER, SOUND_TRACKS.flac) : HEADER);
    socket.onClose(() => (this.isOpen = false));
  }

  /** Send this many bytes that mean nothing, in many messages. */
  fill(size: number) {
    const box = Buffer.alloc(size);
    box.writeUInt32BE(size, 0);
    box.write("free", 4, "latin1");

    for (let at = 0; at < size; at += 65536) {
      this.socket.send(box.subarray(at, at + 65536));
    }
  }

  send(seconds: number) {
    for (let i = 0; i < seconds; i++) {
      const second = this.next++;
      this.socket.send(PIECES[second]);

      if (this.loudness !== undefined) {
        makeSecond(second, this.loudness).forEach((piece) =>
          this.socket.send(piece),
        );
      }
    }
  }

  /** Send the whole clip, as fast as a camera would. */
  play() {
    this.send(2);
    const timer = setInterval(() => {
      if (this.isOpen && this.next < PIECES.length) {
        this.send(1);
      } else {
        clearInterval(timer);
      }
    }, 1000);
  }

  /** The camera or the server is gone. */
  hangUp() {
    this.isOpen = false;
    return this.socket.close();
  }
}

/** What the clip is. */
const CLIP_CODECS = "vp09.00.10.08";

/** The settings of a front door with such a video. */
export function videoSettings(
  webrtc: Record<string, unknown> = { candidates: [], ice_servers: [] },
) {
  return { go2rtc: { streams: { front_door: ["rtsp://camera"] }, webrtc } };
}

/** The server that sends a video. */
export class VideoServer {
  /** It ends every connection at once while this is true. */
  isDown = false;
  /** How many connections it has ended like that. */
  refused = 0;
  /** Every video begins at once, instead of when a test wants it to. */
  startsItself = false;
  /** Every time that the page has asked for the video. */
  readonly connections: VideoConnection[] = [];

  /**
   * @param codecs What it says that the video needs
   * @param loudness Of the sound, up to 1. Without it, there's no sound
   */
  constructor(
    private readonly codecs = CLIP_CODECS,
    private readonly loudness?: number,
  ) {}

  /** The page opens a connection. */
  accept(socket: WebSocketRoute) {
    if (this.isDown) {
      this.refused++;
      void socket.close();
      return;
    }

    socket.onMessage((message) => {
      if (JSON.parse(message.toString()).type === "mse") {
        const connection = new VideoConnection(
          socket,
          this.codecs,
          this.loudness,
        );
        this.connections.push(connection);

        if (this.startsItself) {
          connection.play();
        }
      }
    });
  }
}

/**
 * Play live videos.
 *
 * @param servers By the names of their streams
 * @returns Everything else that the page has asked for, which is worse and costs the
 *   server more
 */
export async function installLiveVideos(
  page: Page,
  servers: Record<string, VideoServer>,
) {
  const others: string[] = [];
  await page.route("**/api/go2rtc/streams/**", (route) =>
    route.fulfill({ json: { producers: [], consumers: [] } }),
  );
  await page.routeWebSocket("**/live/**", (socket) => {
    const [, stream] =
      /live\/mse\/api\/ws\?src=(\w+)$/.exec(socket.url()) ?? [];

    if (stream in servers) {
      servers[stream].accept(socket);
    } else {
      others.push(socket.url());
    }
  });
  return { others };
}

/** Play the video of the front door. */
export async function installLiveVideo(
  page: Page,
  codecs?: string,
  stream = "front_door",
) {
  const server = new VideoServer(codecs);
  const { others } = await installLiveVideos(page, { [stream]: server });
  return { connections: server.connections, others, server };
}
