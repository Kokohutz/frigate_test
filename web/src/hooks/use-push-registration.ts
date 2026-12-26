import axios from "axios";
import { useCallback, useEffect, useState } from "react";
import { isIOS, isIPad13 } from "react-device-detect";
import { baseUrl } from "@/api/baseUrl";
import { isPWA } from "@/utils/isPWA";

const WORKER = `${baseUrl}notifications-worker.js`;

/** Why a browser can't show notifications. */
export type PushObstacle =
  /** Browsers only allow it on secure pages. */
  | "insecure"
  /** iPhones and iPads only allow it for apps on the home screen. */
  | "not_installed"
  | "unsupported"
  /** Somebody has forbidden it in the browser. */
  | "blocked";

export type PushState = "unknown" | "off" | "on" | PushObstacle;

/** Whether this browser gets notifications for the logged-in user, and how to change that. */
export function usePushRegistration() {
  const [state, setState] = useState<PushState>(getObstacle() ?? "unknown");

  const look = useCallback(async () => {
    const obstacle = getObstacle();
    setState(
      obstacle ?? ((await isRegistered().catch(() => false)) ? "on" : "off"),
    );
  }, []);

  // it can be allowed or forbidden in the browser's own settings at any time
  useEffect(() => {
    look();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [look]);

  /** Only works right after somebody has tapped on something. */
  const register = useCallback(async () => {
    const permission = await Notification.requestPermission();

    if (permission !== "granted") {
      setState(getObstacle() ?? "off");
      return false;
    }

    const { data: key } = await axios.get<string>("notifications/pubkey");
    const subscription = await subscribe(key);

    try {
      await axios.post("notifications/register", { sub: subscription });
    } catch (error) {
      await subscription.unsubscribe();
      throw error;
    }

    setState("on");
    return true;
  }, []);

  const unregister = useCallback(async () => {
    const worker = await findWorker();
    const subscription = await worker?.pushManager.getSubscription();

    if (subscription) {
      const { endpoint } = subscription;
      await axios.post("notifications/unregister", { endpoint });
      await subscription.unsubscribe();
    }

    await worker?.unregister();
    setState("off");
  }, []);

  return { state, register, unregister };
}

function getObstacle(): PushObstacle | null {
  if (!window.isSecureContext) {
    return "insecure";
  }

  if (!("Notification" in window) || !("serviceWorker" in navigator)) {
    return (isIOS || isIPad13) && !isPWA ? "not_installed" : "unsupported";
  }

  return Notification.permission === "denied" ? "blocked" : null;
}

async function findWorker() {
  const worker = await navigator.serviceWorker.getRegistration(WORKER);
  return worker?.scope === baseUrl ? worker : undefined;
}

async function isRegistered(): Promise<boolean> {
  const worker = await findWorker();
  // there may be a new version of it
  worker?.update().catch(() => {});
  const subscription = await worker?.pushManager.getSubscription();

  if (!subscription) {
    return false;
  }

  // the server may have forgotten it, or it belongs to another user
  const { endpoint } = subscription;
  const { data } = await axios.post<{ registered: boolean }>(
    "notifications/registered",
    { endpoint },
  );
  return data.registered;
}

async function subscribe(key: string): Promise<PushSubscription> {
  const worker = await navigator.serviceWorker.register(WORKER, {
    updateViaCache: "none",
  });
  await waitUntilActive(worker);
  const options = { userVisibleOnly: true, applicationServerKey: key };

  try {
    return await worker.pushManager.subscribe(options);
  } catch {
    // it still has one with another key, from before Frigate was set up anew
    const old = await worker.pushManager.getSubscription();
    await old?.unsubscribe();
    return worker.pushManager.subscribe(options);
  }
}

async function waitUntilActive({
  active,
  installing,
  waiting,
}: ServiceWorkerRegistration): Promise<void> {
  const worker = installing ?? waiting;

  if (active || !worker) {
    return;
  }

  return new Promise((resolve, reject) => {
    worker.addEventListener("statechange", () => {
      if (worker.state === "activated") {
        resolve();
      } else if (worker.state === "redundant") {
        reject(new Error("The browser doesn't start the service worker"));
      }
    });
  });
}
