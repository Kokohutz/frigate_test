import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { baseUrl } from "@/api/baseUrl";
import type { FrigateConfig } from "@/types/frigateConfig";
import { webRTCIceServers } from "@/utils/webrtcUtil";

type CameraSpeakerOptions = {
  /** The stream in go2rtc through which sound gets to the camera. */
  stream: string;
  /** What the camera gets to hear. Without it, there's no connection. */
  sound: MediaStream | null;
  /** Called if the camera doesn't take it, such as when somebody else talks through it. */
  onRefuse: (reason: unknown) => void;
};

/**
 * Sends sound to the speaker of a camera.
 *
 * That's a connection of its own, which the video doesn't notice: go2rtc only looks for
 * a microphone in what the browser says first.
 *
 * @returns Whether the camera gets to hear it
 */
export function useCameraSpeaker({
  stream,
  sound,
  onRefuse,
}: CameraSpeakerOptions): boolean {
  const { data: config } = useSWR<FrigateConfig>("config");
  // other changes of the config must not interrupt anybody
  const iceServersKey = JSON.stringify(
    config?.go2rtc?.webrtc?.ice_servers ?? [],
  );
  const iceServers = useMemo(
    () => webRTCIceServers(JSON.parse(iceServersKey)),
    [iceServersKey],
  );

  const [isConnected, setIsConnected] = useState(false);
  const reportRefusal = useRef(onRefuse);
  reportRefusal.current = onRefuse;

  useEffect(() => {
    if (!sound) {
      return;
    }

    let isOver = false;
    const fail = (reason: unknown) => {
      if (!isOver) {
        // eslint-disable-next-line no-console
        console.error(`${stream} - Can't talk to the camera:`, reason);
        reportRefusal.current(reason);
      }
    };

    const peer = new RTCPeerConnection({
      bundlePolicy: "max-bundle",
      iceServers,
    });
    sound
      .getTracks()
      .forEach((track) =>
        peer.addTransceiver(track, { direction: "sendonly" }),
      );
    peer.addEventListener("connectionstatechange", () => {
      setIsConnected(peer.connectionState === "connected");

      if (peer.connectionState === "failed") {
        fail("the connection was lost");
      }
    });

    const url = baseUrl.replace(/^http/, "ws");
    const line = new WebSocket(
      `${url}live/webrtc/api/ws?src=${encodeURIComponent(stream)}`,
    );
    const tell = (type: string, value: string | undefined) =>
      line.readyState === WebSocket.OPEN &&
      line.send(JSON.stringify({ type, value }));

    line.addEventListener("open", async () => {
      peer.addEventListener("icecandidate", ({ candidate }) => {
        if (candidate) {
          tell("webrtc/candidate", candidate.candidate);
        }
      });

      try {
        await peer.setLocalDescription(await peer.createOffer());
        tell("webrtc/offer", peer.localDescription?.sdp);
      } catch (reason) {
        fail(reason);
      }
    });
    line.addEventListener("error", () => fail("no answer"));
    line.addEventListener("message", async ({ data }) => {
      const { type, value } = JSON.parse(data) as {
        type: string;
        value: string;
      };

      try {
        if (type === "webrtc/candidate") {
          await peer.addIceCandidate({ candidate: value, sdpMid: "0" });
        } else if (type === "webrtc/answer") {
          await peer.setRemoteDescription({ type: "answer", sdp: value });
        } else if (type === "error") {
          // such as a camera that somebody else talks through
          fail(value);
        }
      } catch (reason) {
        fail(reason);
      }
    });

    return () => {
      isOver = true;
      line.close();
      peer.close();
      setIsConnected(false);
    };
  }, [sound, stream, iceServers]);

  return isConnected;
}
