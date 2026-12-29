import axios from "axios";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { CameraConfig } from "@/types/frigateConfig";
import { LivePlayerMode } from "@/types/live";
import {
  downloadSnapshot,
  fetchCameraSnapshot,
  generateSnapshotFilename,
  grabVideoSnapshot,
  SnapshotResult,
} from "@/utils/snapshotUtil";

export type CameraCapture = {
  /** Somebody has started a recording by hand. */
  isRecording: boolean;
  toggleRecording: () => void;
  isSnapshotLoading: boolean;
  takeSnapshot: () => Promise<void>;
};

/** Saves what a live camera shows right now, as a picture or as a recording. */
export function useCameraCapture(
  camera: CameraConfig,
  isRestreamed: boolean,
  preferredLiveMode: LivePlayerMode,
): CameraCapture {
  const { t } = useTranslation(["views/live"]);

  const recordingEventIdRef = useRef<string | null>(null);
  const [isRecording, setIsRecording] = useState(false);
  const [activeToastId, setActiveToastId] = useState<string | number | null>(
    null,
  );

  const createEvent = useCallback(async () => {
    try {
      const response = await axios.post(
        `events/${camera.name}/on_demand/create`,
        {
          include_recording: true,
          duration: null,
        },
      );

      if (response.data.success) {
        recordingEventIdRef.current = response.data.event_id;
        setIsRecording(true);
        const toastId = toast.success(
          <div className="flex flex-col space-y-3">
            <div className="font-semibold">{t("manualRecording.started")}</div>
            {!camera.record.enabled ||
              (camera.record.alerts.retain.days == 0 && (
                <div>{t("manualRecording.recordDisabledTips")}</div>
              ))}
          </div>,
          {
            position: "top-center",
            duration: 10000,
          },
        );
        setActiveToastId(toastId);
      }
    } catch {
      toast.error(t("manualRecording.failedToStart"), {
        position: "top-center",
      });
    }
  }, [camera, t]);

  const endEvent = useCallback(() => {
    if (activeToastId) {
      toast.dismiss(activeToastId);
    }
    try {
      if (recordingEventIdRef.current) {
        axios.put(`events/${recordingEventIdRef.current}/end`, {
          end_time: Math.ceil(Date.now() / 1000),
        });
        recordingEventIdRef.current = null;
        setIsRecording(false);
        toast.success(t("manualRecording.ended"), {
          position: "top-center",
        });
      }
    } catch {
      toast.error(t("manualRecording.failedToEnd"), {
        position: "top-center",
      });
    }
  }, [activeToastId, t]);

  const endEventViaBeacon = useCallback(() => {
    if (!recordingEventIdRef.current) return;

    const url = `${window.location.origin}/api/events/${recordingEventIdRef.current}/end`;
    const payload = JSON.stringify({
      end_time: Math.ceil(Date.now() / 1000),
    });

    // this needs to be a synchronous XMLHttpRequest to guarantee the PUT
    // reaches the server before the browser kills the page
    const xhr = new XMLHttpRequest();
    try {
      xhr.open("PUT", url, false);
      xhr.setRequestHeader("Content-Type", "application/json");
      xhr.setRequestHeader("X-CSRF-TOKEN", "1");
      xhr.setRequestHeader("X-CACHE-BYPASS", "1");
      xhr.withCredentials = true;
      xhr.send(payload);
    } catch {
      // Silently ignore errors during unload
    }
  }, []);

  const handleEventButtonClick = useCallback(() => {
    if (isRecording) {
      endEvent();
    } else {
      createEvent();
    }
  }, [createEvent, endEvent, isRecording]);

  const [isSnapshotLoading, setIsSnapshotLoading] = useState(false);

  const handleSnapshotClick = useCallback(async () => {
    setIsSnapshotLoading(true);
    try {
      let result: SnapshotResult;

      if (isRestreamed && preferredLiveMode !== "jsmpeg") {
        // For restreamed streams with video elements (MSE/WebRTC), grab directly from video element
        result = await grabVideoSnapshot();
      } else {
        // For detect stream or JSMpeg players, use the API endpoint
        result = await fetchCameraSnapshot(camera.name);
      }

      if (result.success) {
        const { dataUrl } = result.data;
        const filename = generateSnapshotFilename(camera.name);
        downloadSnapshot(dataUrl, filename);
        toast.success(t("snapshot.downloadStarted"));
      } else {
        toast.error(t("snapshot.captureFailed"));
      }
    } finally {
      setIsSnapshotLoading(false);
    }
  }, [camera.name, isRestreamed, preferredLiveMode, t]);

  useEffect(() => {
    // Handle page unload/close (browser close, tab close, refresh, navigation to external site)
    const handleBeforeUnload = () => {
      if (recordingEventIdRef.current) {
        endEventViaBeacon();
      }
    };

    window.addEventListener("beforeunload", handleBeforeUnload);

    // ensure manual event is stopped when component unmounts
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);

      if (recordingEventIdRef.current) {
        endEvent();
      }
    };
    // mount/unmount only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return {
    isRecording,
    toggleRecording: handleEventButtonClick,
    isSnapshotLoading,
    takeSnapshot: handleSnapshotClick,
  };
}
