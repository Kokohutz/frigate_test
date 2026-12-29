import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { baseUrl } from "@/api/baseUrl";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { TwoWayTalkError } from "@/types/live";
import { webRTCIceServers } from "@/utils/webrtcUtil";

type MicrophoneOptions = {
  /** The stream in go2rtc through which sound gets to the camera. */
  stream: string;
  /** Whether there has to be a connection, also without anybody talking. */
  isWanted: boolean;
  isTalking: boolean;
  onError: (error: TwoWayTalkError) => void;
};

export type Microphone = {
  /** Null as long as it isn't on. */
  sound: MediaStream | null;
  /** Whether the camera gets to hear it. */
  isConnected: boolean;
};

/**
 * Sends the sound of this device's microphone to the speaker of a camera.
 *
 * That's a connection of its own, which the video doesn't notice: go2rtc only looks for
 * a microphone in what the browser says first.
 */
export function useMicrophone({
  stream,
  isWanted,
  isTalking,
  onError,
}: MicrophoneOptions): Microphone {
  const { data: config } = useSWR<FrigateConfig>("config");
  // other changes of the config must not interrupt anybody
  const iceServersKey = JSON.stringify(
    config?.go2rtc?.webrtc?.ice_servers ?? [],
  );
  const iceServers = useMemo(
    () => webRTCIceServers(JSON.parse(iceServersKey)),
    [iceServersKey],
  );

  const [sound, setSound] = useState<MediaStream | null>(null);
  const [isConnected, setIsConnected] = useState(false);
  const reportError = useRef(onError);
  reportError.current = onError;

  useEffect(() => {
    if (!isWanted) {
      return;
    }

    let isOver = false;
    let ownSound: MediaStream | null = null;
    let connection: RTCPeerConnection | null = null;
    let socket: WebSocket | null = null;

    const fail = (error: TwoWayTalkError, reason: unknown) => {
      if (!isOver) {
        // eslint-disable-next-line no-console
        console.error(`${stream} - Can't talk to the camera:`, reason);
        reportError.current(error);
      }
    };

    const connect = async () => {
      try {
        ownSound = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
      } catch (reason) {
        fail("microphone", reason);
        return;
      }

      if (isOver) {
        ownSound.getTracks().forEach((track) => track.stop());
        return;
      }

      setSound(ownSound);
      const peer = new RTCPeerConnection({
        bundlePolicy: "max-bundle",
        iceServers,
      });
      connection = peer;
      ownSound
        .getTracks()
        .forEach((track) =>
          peer.addTransceiver(track, { direction: "sendonly" }),
        );
      peer.addEventListener("connectionstatechange", () => {
        setIsConnected(peer.connectionState === "connected");

        if (peer.connectionState === "failed") {
          fail("refused", "the connection was lost");
        }
      });

      const url = baseUrl.replace(/^http/, "ws");
      const line = new WebSocket(
        `${url}live/webrtc/api/ws?src=${encodeURIComponent(stream)}`,
      );
      socket = line;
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
          fail("refused", reason);
        }
      });
      line.addEventListener("error", () => fail("refused", "no answer"));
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
            fail("refused", value);
          }
        } catch (reason) {
          fail("refused", reason);
        }
      });
    };

    void connect();

    return () => {
      isOver = true;
      ownSound?.getTracks().forEach((track) => track.stop());
      socket?.close();
      connection?.close();
      setSound(null);
      setIsConnected(false);
    };
  }, [isWanted, stream, iceServers]);

  useEffect(() => {
    sound?.getAudioTracks().forEach((track) => {
      track.enabled = isTalking;
    });
  }, [sound, isTalking]);

  return { sound, isConnected };
}
