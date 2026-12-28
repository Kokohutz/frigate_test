import type { FoundCamera } from "@/types/cameraFinder";
import { CAMERA_BRANDS, type WizardFormData } from "@/types/cameraWizard";
import { streamEndpoint } from "@/utils/vpnUtil";

type Filled = Pick<
  WizardFormData,
  "host" | "probeMode" | "onvifPort" | "brandTemplate" | "customUrl"
>;

/** Whether it doesn't let any program in, only its own app. */
export const isClosed = ({ onvif_port, rtsp_port }: FoundCamera) =>
  onvif_port === null && rtsp_port === null;

/** What the wizard needs to know about a camera to go on. */
export function fillIn(camera: FoundCamera): Filled {
  const { host, make, onvif_port, rtsp_port } = camera;

  // it can tell the addresses of its streams
  if (onvif_port !== null || rtsp_port === null) {
    return {
      host,
      probeMode: true,
      onvifPort: onvif_port ?? 80,
      ...(make && { brandTemplate: make }),
    };
  }

  // the usual address of its make, if that's where it offers its video
  const example = CAMERA_BRANDS.find(({ value }) => value === make)?.exampleUrl;

  if (make && example && usesPort(example, rtsp_port)) {
    return { host, probeMode: false, brandTemplate: make };
  }

  return {
    host,
    probeMode: false,
    brandTemplate: "other",
    customUrl: `rtsp://${host}:${rtsp_port}/`,
  };
}

const usesPort = (example: string, port: number) =>
  // Reolink has two, and the second one is for RTSP
  example
    .split(" or ")
    .some(
      (url) => url.startsWith("rtsp://") && streamEndpoint(url)?.port === port,
    );
