import type { FoundCamera } from "@/types/cameraFinder";
import type { WizardFormData } from "@/types/cameraWizard";
import { streamEndpoint } from "@/utils/vpnUtil";

/** Whether it doesn't let any program in, only its own app. */
export const isClosed = ({ onvif_port, rtsp_port }: FoundCamera) =>
  onvif_port === null && rtsp_port === null;

/** An address of a stream, as opposed to the one of a camera. */
const IS_URL = /^(rtsps?|rtmps?|https?):\/\/\S+$/;
const IS_HOST = /^([a-z0-9.-]+)(?::(\d{1,5}))?$/i;

/** Read what somebody has typed as address, null if it can't be one. */
export function readAddress(
  text: string,
): Pick<WizardFormData, "host" | "customUrl"> | null {
  const address = text.trim();

  if (IS_URL.test(address)) {
    return { host: streamEndpoint(address)?.host, customUrl: address };
  }

  const [, host, port] = IS_HOST.exec(address) ?? [];
  return host && Number(port ?? 1) >= 1 && Number(port ?? 1) <= 65535
    ? { host, customUrl: undefined }
    : null;
}

/** Write a login into the address of a stream, if it has none. */
export function addLogin(url: string, user = "", password = ""): string {
  return user && !/^\w+:\/\/[^/]*@/.test(url)
    ? url.replace("://", `://${user}:${password}@`)
    : url;
}
