/** A camera that turns, zooms and has a speaker, and a go2rtc that passes sound on. */
import type { FrigateApp } from "../fixtures/frigate-test";
import type { DeepPartial } from "../fixtures/mock-data/config";
import type { UserProfile } from "../fixtures/mock-data/profile";
import type { CameraAbilities } from "../../src/hooks/use-camera-abilities";
import { installWsFrameCapture } from "./ws-frames";

export const CAMERA = "front_door";

const EVERYTHING: CameraAbilities = {
  state: "found",
  abilities: {
    make: "Tapo",
    model: "C225",
    turns: true,
    zooms: true,
    focuses: false,
    presets: 2,
    speaker: true,
    microphone: true,
  },
  make: "tplink",
  talk: "rtsp",
  talk_trouble: null,
  can_move: false,
  can_talk: false,
};

type Home = {
  /** What's set up already. */
  moves?: boolean;
  talks?: boolean;
  features?: string[];
  /** What the camera says about itself, where it isn't the usual. */
  camera?: DeepPartial<CameraAbilities>;
  profile?: UserProfile;
};

export class RemoteServer {
  /** What was sent to set it up. */
  setUps: Record<string, unknown>[] = [];
  questions: { login: unknown; is_new: boolean }[] = [];
  answer: CameraAbilities;
  /** How often a page has asked for the video of the camera. */
  views = 0;
  /** The password that the app of the camera has, if somebody checks it. */
  appPassword: string | null = null;
  /** What somebody who listens gets: how loud it is, and how it ended. */
  sound: Record<string, unknown>[] = [];
  /** How often the controls weren't ready yet. */
  notReady = 0;

  constructor(private readonly home: Home) {
    this.answer = {
      ...EVERYTHING,
      can_move: !!home.moves,
      can_talk: !!home.talks,
      ...(home.camera as Partial<CameraAbilities>),
    };
  }

  get features() {
    return this.home.features ?? ["pt", "zoom"];
  }
}

declare global {
  interface Window {
    /** The microphones that somebody hears right now: whether each sends sound. */
    __microphones: MediaStreamTrack[];
  }
}

/** Open the page of the camera. */
export async function openCamera(app: FrigateApp, home: Home = {}) {
  const { page } = app;
  const server = new RemoteServer(home);
  const install = () =>
    app.installDefaults({
      profile: home.profile,
      config: {
        cameras: {
          [CAMERA]: {
            onvif: { host: server.answer.can_move ? "10.0.0.50" : "" },
          },
        },
        go2rtc: {
          streams: { [CAMERA]: ["rtsp://camera"] },
          webrtc: { candidates: ["10.0.0.2:8555"], ice_servers: [] },
        },
      },
    });
  const routes = async () => {
    await page.route(`**/api/go2rtc/streams/${CAMERA}**`, (route) => {
      server.views++;
      return route.fulfill({
        json: {
          producers: [
            {
              medias: [
                // this one isn't for WebRTC, which must not keep anybody from talking
                "video, recvonly, H265",
                "audio, recvonly, MPEG4-GENERIC/16000",
                ...(server.answer.can_talk
                  ? ["audio, sendonly, PCMA/8000"]
                  : []),
              ],
            },
          ],
          consumers: [],
        },
      });
    });
    await page.route(`**/api/${CAMERA}/ptz/info`, (route) =>
      route.fulfill({
        json:
          server.notReady-- > 0
            ? {}
            : {
                name: CAMERA,
                features: server.features,
                presets: ["Gate", "Garden"],
                profiles: [],
              },
      }),
    );
    await page.route(`**/api/${CAMERA}/remote/find`, (route) => {
      server.questions.push(route.request().postDataJSON());
      return route.fulfill({ json: server.answer });
    });
    await page.route(`**/api/${CAMERA}/remote/set_up`, async (route) => {
      const wish = route.request().postDataJSON();
      server.setUps.push(wish);

      if (server.appPassword && wish.app_password !== server.appPassword) {
        return route.fulfill({
          status: 422,
          json: { success: false, message: "Wrong", code: "refused" },
        });
      }

      server.answer = {
        ...server.answer,
        can_move: server.answer.can_move || wish.move,
        can_talk: server.answer.can_talk || wish.talk,
      };
      await install();
      await routes();
      return route.fulfill({ json: { success: true, needs_restart: false } });
    });
    await page.route(`**/api/${CAMERA}/sound`, (route) =>
      route.fulfill({
        contentType: "application/x-ndjson",
        body: server.sound.map((line) => JSON.stringify(line) + "\n").join(""),
      }),
    );
  };

  await install();
  await routes();
  await installWsFrameCapture(page);
  await page.addInitScript(pretendMicrophone);
  await page.routeWebSocket("**/live/webrtc/**", (socket) =>
    socket.onMessage((message) => {
      if (JSON.parse(message.toString()).type === "webrtc/offer") {
        socket.send(JSON.stringify({ type: "webrtc/answer", value: "" }));
      }
    }),
  );
  await app.goto(`/#${CAMERA}`);

  return {
    server,
    remote: page.getByTestId("camera-remote"),
    offer: page.getByTestId("remote-offer"),
    talk: page.getByRole("button", { name: "Talk through the camera" }),
    /** What the camera was told to do. */
    moves: () =>
      page.evaluate(() =>
        window.__sentWsFrames
          .filter((frame) => frame.includes("/ptz"))
          .map((frame) => JSON.parse(frame).payload as string),
      ),
    /** What comes out of the camera: nothing, silence or a voice. */
    speaker: () =>
      page.evaluate(() => {
        const [track] = window.__microphones;
        return !track ? "nothing" : track.enabled ? "voice" : "silence";
      }),
  };
}

/** A browser with a microphone, whose connections always work. */
function pretendMicrophone() {
  window.__microphones = [];

  class Connection extends EventTarget {
    connectionState = "new";
    iceConnectionState = "new";
    localDescription: unknown = null;
    oniceconnectionstatechange: (() => void) | null = null;
    private tracks: MediaStreamTrack[] = [];

    addTransceiver(what: MediaStreamTrack | string) {
      if (typeof what !== "string") {
        this.tracks.push(what);
      }
    }

    async createOffer() {
      return { type: "offer", sdp: "" };
    }

    async setLocalDescription(description: unknown) {
      this.localDescription = description;
    }

    async addIceCandidate() {}

    async setRemoteDescription() {
      this.connectionState = this.iceConnectionState = "connected";
      window.__microphones.push(...this.tracks);
      this.dispatchEvent(new Event("connectionstatechange"));
      this.oniceconnectionstatechange?.();
    }

    close() {
      window.__microphones = window.__microphones.filter(
        (track) => !this.tracks.includes(track),
      );
    }
  }

  Object.assign(window, { RTCPeerConnection: Connection });
  Object.defineProperty(navigator, "mediaDevices", {
    value: {
      getUserMedia: async () => {
        const context = new AudioContext();
        const microphone = context.createMediaStreamDestination();
        const tone = context.createOscillator();
        tone.connect(microphone);
        tone.start();
        return microphone.stream;
      },
    },
  });
}
