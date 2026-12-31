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

  constructor(
    private readonly socket: WebSocketRoute,
    codecs: string,
  ) {
    const value = `video/mp4; codecs="${codecs}"`;
    socket.send(JSON.stringify({ type: "mse", value }));
    socket.send(HEADER);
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
      this.socket.send(PIECES[this.next++]);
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

/** The settings of a front door with such a video. */
export function videoSettings(
  webrtc: Record<string, unknown> = { candidates: [], ice_servers: [] },
) {
  return { go2rtc: { streams: { front_door: ["rtsp://camera"] }, webrtc } };
}

/** The server that sends the video. */
export class VideoServer {
  /** It ends every connection at once while this is true. */
  isDown = false;
  /** How many connections it has ended like that. */
  refused = 0;
}

/**
 * Play the video of the front door.
 *
 * @returns Every time that the page has asked for it, and for something else, which is
 *   worse and costs the server more
 */
export async function installLiveVideo(
  page: Page,
  codecs = "vp09.00.10.08",
  stream = "front_door",
) {
  const connections: VideoConnection[] = [];
  const others: string[] = [];
  const server = new VideoServer();
  await page.route("**/api/go2rtc/streams/front_door**", (route) =>
    route.fulfill({ json: { producers: [], consumers: [] } }),
  );
  await page.routeWebSocket("**/live/**", (socket) => {
    if (socket.url().endsWith(`live/mse/api/ws?src=${stream}`)) {
      if (server.isDown) {
        server.refused++;
        void socket.close();
        return;
      }

      socket.onMessage((message) => {
        if (JSON.parse(message.toString()).type === "mse") {
          connections.push(new VideoConnection(socket, codecs));
        }
      });
    } else {
      others.push(socket.url());
    }
  });
  return { connections, others, server };
}
