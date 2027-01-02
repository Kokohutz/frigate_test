import { useEffect, useRef, useState } from "react";
import type { TwoWayTalkError } from "@/types/live";
import { useCameraSpeaker } from "./use-camera-speaker";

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

/** Sends the sound of this device's microphone to the speaker of a camera. */
export function useMicrophone({
  stream,
  isWanted,
  isTalking,
  onError,
}: MicrophoneOptions): Microphone {
  const [sound, setSound] = useState<MediaStream | null>(null);
  const reportError = useRef(onError);
  reportError.current = onError;

  useEffect(() => {
    if (!isWanted) {
      return;
    }

    let isOver = false;
    let ownSound: MediaStream | null = null;
    const giveBack = () =>
      ownSound?.getTracks().forEach((track) => track.stop());

    navigator.mediaDevices
      .getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      })
      .then(
        (sound) => {
          ownSound = sound;

          if (isOver) {
            giveBack();
          } else {
            setSound(sound);
          }
        },
        (reason) => {
          if (!isOver) {
            // eslint-disable-next-line no-console
            console.error(`${stream} - No microphone:`, reason);
            reportError.current("microphone");
          }
        },
      );

    return () => {
      isOver = true;
      giveBack();
      setSound(null);
    };
  }, [isWanted, stream]);

  useEffect(() => {
    sound?.getAudioTracks().forEach((track) => {
      track.enabled = isTalking;
    });
  }, [sound, isTalking]);

  const isConnected = useCameraSpeaker({
    stream,
    // at once, as somebody else may wait for the camera
    sound: isWanted ? sound : null,
    onRefuse: () => onError("refused"),
  });

  return { sound, isConnected };
}
