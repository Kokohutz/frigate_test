import axios from "axios";
import useSWR from "swr";

export type CameraAbilities = {
  /** Whether the camera has told what it can do, and why it hasn't. */
  state: "found" | "login" | "silent" | "no_address";
  abilities: {
    make: string;
    model: string;
    turns: boolean;
    zooms: boolean;
    focuses: boolean;
    /** How many places it has saved. */
    presets: number;
    speaker: boolean;
    microphone: boolean;
  } | null;
  make: string | null;
  /** How sound gets to its speaker, null if it doesn't. */
  talk: "rtsp" | "tapo" | "vigi" | "hikvision" | null;
  /**
   * Why nobody can talk through it: it only lets its own app do that, or it doesn't take
   * the password in the settings.
   */
  talk_trouble: "closed" | "refused" | null;
  /** What's already set up. */
  can_move: boolean;
  can_talk: boolean;
};

export type CameraLogin = { user: string; password: string };

/** Ask a camera itself what it can do, or take what it has answered before. */
export async function askCamera(
  camera: string,
  login: CameraLogin | null = null,
  isNew = false,
): Promise<CameraAbilities> {
  const { data } = await axios.post<CameraAbilities>(`${camera}/remote/find`, {
    login,
    is_new: isNew,
  });
  return data;
}

/** What a camera can do. Only admins may ask. */
export function useCameraAbilities(camera: string, isWanted: boolean) {
  return useSWR(
    isWanted ? ["camera-abilities", camera] : null,
    () => askCamera(camera),
    {
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      revalidateIfStale: false,
      shouldRetryOnError: false,
    },
  );
}

/** Whether somebody could make it possible to talk through a camera. */
export function hasTalkToSetUp(data: CameraAbilities | undefined): boolean {
  return newAbilities(data).talk || !!data?.talk_trouble;
}

/** What could be turned on, as the camera can do it but Frigate doesn't use it. */
export function newAbilities(data: CameraAbilities | undefined): {
  move: boolean;
  talk: boolean;
} {
  const { turns, zooms } = data?.abilities ?? { turns: false, zooms: false };
  return {
    move: !!data && (turns || zooms) && !data.can_move,
    talk: !!data?.talk && !data.can_talk,
  };
}
