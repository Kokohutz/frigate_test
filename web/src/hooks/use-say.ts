import { useCallback, useEffect, useRef, useState } from "react";
import { voiceMaker, type Speech } from "@/lib/voice/voice";
import { useCameraSpeaker } from "./use-camera-speaker";

/** Seconds of silence at first, as the speaker of a camera needs a moment to turn on. */
const LEAD = 0.3;
/** And afterwards, until the last word has got there. */
const REST = 0.7;

export type SayError =
  /** There's nothing in the text that the voice knows. */
  | "empty"
  /** This device couldn't make the voice. */
  | "voice"
  /** The camera doesn't take the sound. */
  | "refused";

export type Say = {
  status: "off" | "preparing" | "connecting" | "speaking";
  /** What's being said, null if nothing is. */
  text: string | null;
  /** Whether it's only for who wrote it, and not for the camera. */
  isHere: boolean;
  /** Has to be called by a click, as browsers don't make any sound otherwise. */
  say: (text: string, voice: string, isHere: boolean) => void;
  stop: () => void;
};

type Sentence = {
  text: string;
  isHere: boolean;
  context: AudioContext;
  /** Where the sound has to go. */
  target: AudioNode;
  /** What the camera gets, null if it's for nobody else. */
  sound: MediaStream | null;
  /** Null until the voice has said it. */
  speech: Speech | null;
  isSpeaking: boolean;
};

type SayOptions = {
  stream: string;
  isPossible: boolean;
  onError: (error: SayError) => void;
};

/** Says typed sentences through a camera, with a voice that this device makes. */
export function useSay({ stream, isPossible, onError }: SayOptions): Say {
  const [sentence, setSentence] = useState<Sentence | null>(null);
  const reportError = useRef(onError);
  reportError.current = onError;
  const context = sentence?.context;
  /** Of what was said last, as the voice may be ready after somebody has stopped it. */
  const latest = useRef<AudioContext | null>(null);

  // whoever leaves, or says something else, ends it
  useEffect(() => {
    if (context) {
      return () => void context.close();
    }
  }, [context]);

  const stop = useCallback(() => {
    latest.current = null;
    setSentence(null);
  }, []);

  const isForCamera = !!sentence?.sound;

  useEffect(() => {
    if (!isPossible && isForCamera) {
      stop();
    }
  }, [isPossible, isForCamera, stop]);

  const say = useCallback(
    (text: string, voice: string, isHere: boolean) => {
      const context = new AudioContext();
      const target = isHere
        ? context.destination
        : context.createMediaStreamDestination();
      setSentence({
        text,
        isHere,
        context,
        target,
        sound:
          target instanceof MediaStreamAudioDestinationNode
            ? target.stream
            : null,
        speech: null,
        isSpeaking: false,
      });
      latest.current = context;
      const fail = (error: SayError) => {
        if (latest.current === context) {
          stop();
          reportError.current(error);
        }
      };
      voiceMaker.say(text, voice).then(
        (speech) => {
          if (!speech) {
            fail("empty");
          } else if (latest.current === context) {
            setSentence((sentence) => sentence && { ...sentence, speech });
          }
        },
        (error) => {
          // eslint-disable-next-line no-console
          console.error("Couldn't make the voice:", error);
          fail("voice");
        },
      );
    },
    [stop],
  );

  const isConnected = useCameraSpeaker({
    stream,
    sound: sentence?.sound ?? null,
    onRefuse: () => {
      stop();
      onError("refused");
    },
  });

  const { target, speech } = sentence ?? {};
  const isReady = !!speech && (isConnected || !!sentence?.isHere);

  useEffect(() => {
    if (!isReady || !context || !target || !speech) {
      return;
    }

    const { samples, rate } = speech;
    const sound = context.createBuffer(1, samples.length, rate);
    sound.copyToChannel(samples, 0);
    const source = context.createBufferSource();
    source.buffer = sound;
    source.connect(target);
    source.start(context.currentTime + LEAD);
    setSentence((sentence) => sentence && { ...sentence, isSpeaking: true });
    let timer: number | undefined;
    source.addEventListener("ended", () => {
      timer = window.setTimeout(stop, REST * 1000);
    });
    return () => {
      window.clearTimeout(timer);
      source.disconnect();
    };
  }, [isReady, context, target, speech, stop]);

  return {
    status: !sentence
      ? "off"
      : sentence.isSpeaking
        ? "speaking"
        : sentence.speech && !sentence.isHere
          ? "connecting"
          : "preparing",
    text: sentence?.text ?? null,
    isHere: !!sentence?.isHere,
    say,
    stop,
  };
}
