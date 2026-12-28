import type { CameraBrand } from "./cameraWizard";

export type FoundCamera = {
  host: string;
  /** What it calls itself. */
  name: string | null;
  model: string | null;
  make: CameraBrand | null;
  onvif_port: number | null;
  rtsp_port: number | null;
  /** The cameras that use it already. A recorder can have several. */
  added: string[];
};

export type FoundCameras = {
  cameras: FoundCamera[];
  /** Where Frigate has looked. */
  networks: string[];
};
