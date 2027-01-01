import { Recording } from "@/types/record";
import { DynamicPlayback } from "@/types/playback";
import { PreviewController } from "../PreviewController";
import { TimeRange, TrackingDetailsSequence } from "@/types/timeline";
import {
  calculateInpointOffset,
  calculateSeekPosition,
} from "@/utils/videoUtil";
import { playWithTemporaryMuteFallback } from "@/utils/videoUtil.ts";

type PlayerMode = "playback" | "scrubbing";

// how long a seek may wait for its `seeked` event before playback starts
// anyway; long enough that a normally completing seek always wins
const SEEK_PLAY_FALLBACK_MS = 1000;

export class DynamicVideoController {
  // main state
  public camera = "";
  private playerController: HTMLVideoElement;
  private previewController: PreviewController | null = null;
  private setNoRecording: (noRecs: boolean) => void;
  private setFocusedItem: (timeline: TrackingDetailsSequence) => void;
  private playerMode: PlayerMode = "playback";

  // whether it's to play. Another source that takes over goes by that, too
  private shouldPlay = true;

  // playback
  private recordings: Recording[] = [];
  private timeRange: TimeRange = { after: 0, before: 0 };
  private inpointOffset: number = 0;
  private annotationOffset: number;

  constructor(
    camera: string,
    playerController: HTMLVideoElement,
    annotationOffset: number,
    defaultMode: PlayerMode,
    setNoRecording: (noRecs: boolean) => void,
    setFocusedItem: (timeline: TrackingDetailsSequence) => void,
  ) {
    this.camera = camera;
    this.playerController = playerController;
    this.annotationOffset = annotationOffset;
    this.playerMode = defaultMode;
    this.setNoRecording = setNoRecording;
    this.setFocusedItem = setFocusedItem;
  }

  /** What to show while scrubbing. There is nothing for some hours. */
  setPreviewController(previewController: PreviewController | null) {
    this.previewController = previewController;
  }

  newPlayback(newPlayback: DynamicPlayback) {
    this.recordings = newPlayback.recordings;
    this.timeRange = newPlayback.timeRange;
    this.inpointOffset = calculateInpointOffset(
      this.timeRange.after,
      this.recordings[0],
    );
  }

  play() {
    this.setShouldPlay(true);
    this.playerController.play();
  }

  pause() {
    this.setShouldPlay(false);
    this.playerController.pause();
  }

  /** Stops until another source is there, and says whether that one plays. */
  waitForSource(play: boolean = true) {
    this.setShouldPlay(play);
    this.playerController.pause();
  }

  /** Notes what somebody wants, also for another source that takes over. */
  setShouldPlay(shouldPlay: boolean) {
    this.shouldPlay = shouldPlay;
    this.playerController.autoplay = shouldPlay;
  }

  /** Before another source loads. Nothing starts while somebody is scrubbing. */
  prepareSource(isScrubbing: boolean) {
    this.playerController.autoplay = this.shouldPlay && !isScrubbing;
  }

  isPlaying(): boolean {
    return this.shouldPlay && !this.playerController.ended;
  }

  seekToTimestamp(time: number, play: boolean = false) {
    this.setShouldPlay(play);
    this.goTo(time, play);
  }

  /** Goes on here with another source. That plays if the one before was to. */
  continueAt(time: number, isScrubbing: boolean) {
    this.goTo(time, this.shouldPlay && !isScrubbing);
  }

  private goTo(time: number, play: boolean) {
    // a seek outside the current playback window is a no-op: the view
    // moves its anchor and chunk on such seeks, and the rebuilt source
    // resumes at the anchor (startPosition plus the post-load seek).
    // Seeking here would only reposition the outgoing source's media
    if (time < this.timeRange.after || time > this.timeRange.before) {
      return;
    }

    if (this.playerMode != "playback") {
      this.playerMode = "playback";
    }

    const seekSeconds = calculateSeekPosition(
      time,
      this.recordings,
      this.inpointOffset,
    );

    this.setNoRecording(seekSeconds === undefined);

    if (seekSeconds === undefined) {
      return;
    }

    if (this.playerController.currentTime === seekSeconds) {
      // seeking to the current position fires no seeked event, so apply
      // the play intent directly (this includes position 0, which the
      // player sits at before its first seek)
      if (play) {
        playWithTemporaryMuteFallback(this.playerController);
      } else {
        this.playerController.pause();
      }
      return;
    }

    this.playerController.currentTime = seekSeconds;

    if (play) {
      this.waitAndPlay();
    } else {
      this.playerController.pause();
    }
  }

  waitAndPlay() {
    return new Promise((resolve) => {
      let fallback: NodeJS.Timeout | undefined;

      const onSeekedHandler = () => {
        clearTimeout(fallback);
        this.playerController.removeEventListener("seeked", onSeekedHandler);

        // somebody may have stopped it in the meantime
        if (this.shouldPlay) {
          playWithTemporaryMuteFallback(this.playerController);
        }

        resolve(undefined);
      };

      this.playerController.addEventListener("seeked", onSeekedHandler, {
        once: true,
      });

      // iOS ManagedMediaSource pauses hls.js buffering, so `seeked` may
      // never fire; playing is what prompts WebKit to resume streaming
      if ("ManagedMediaSource" in window) {
        fallback = setTimeout(onSeekedHandler, SEEK_PLAY_FALLBACK_MS);
      }
    });
  }

  seekToTimelineItem(timeline: TrackingDetailsSequence) {
    this.playerController.pause();
    this.seekToTimestamp(timeline.timestamp + this.annotationOffset);
    this.setFocusedItem(timeline);
  }

  getProgress(playerTime: number): number {
    // take a player time in seconds and convert to timestamp in timeline
    const recordings = this.recordings || [];
    let totalTime = 0;
    for (const segment of recordings) {
      if (totalTime + segment.duration > playerTime) {
        // playlist media from before the span's wall start (keyframe
        // back-snap lead-in) clamps to the span start
        const wallLength = segment.end_time - segment.start_time;
        const leadIn = Math.max(0, segment.duration - wallLength);
        return (
          segment.start_time + Math.max(0, playerTime - totalTime - leadIn)
        );
      }
      totalTime += segment.duration;
    }

    // past the modeled total: clamp to the covered end rather than
    // reporting wall-clock zero
    return recordings.length > 0
      ? recordings[recordings.length - 1].end_time
      : 0;
  }

  /** When the picture that's on the screen right now was recorded. */
  getCurrentTimestamp(): number {
    return this.getProgress(
      this.playerController.currentTime + this.inpointOffset,
    );
  }

  scrubToTimestamp(time: number, saveIfNotReady: boolean = false) {
    const scrubResult = this.previewController?.scrubToTimestamp(time);

    if (!scrubResult && saveIfNotReady) {
      this.previewController?.setNewPreviewStartTime(time);
    }

    // pause even when no preview can render this range: a hidden player
    // left running reports stale times once the drag releases, bouncing
    // the handlebar back and sometimes swallowing the release seek
    if (this.playerMode != "scrubbing") {
      this.playerMode = "scrubbing";
      this.playerController.pause();
    }
  }

  hasRecordingAtTime(time: number): boolean {
    if (!this.recordings || this.recordings.length == 0) {
      return false;
    }

    return (
      this.recordings.find(
        (segment) => segment.start_time <= time && segment.end_time >= time,
      ) != undefined
    );
  }
}

export default typeof DynamicVideoController;
