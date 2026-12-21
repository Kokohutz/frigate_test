/**
 * Settings views added by this fork, loaded on demand.
 *
 * `pages/Settings.tsx` imports every view eagerly, so each one would land in
 * the Settings chunk that every settings page downloads. These views are only
 * opened occasionally, so they are split into their own chunks. Each wrapper
 * brings its own Suspense boundary, which keeps the change to the upstream
 * Settings page down to its import lines.
 */
import { ComponentType, lazy, Suspense } from "react";
import ActivityIndicator from "@/components/indicators/activity-indicator";

function lazyView(load: () => Promise<{ default: ComponentType }>) {
  const View = lazy(load);
  return function LazySettingsView() {
    return (
      <Suspense
        fallback={
          <div className="flex size-full items-center justify-center py-16">
            <ActivityIndicator />
          </div>
        }
      >
        <View />
      </Suspense>
    );
  };
}

export const VpnTunnelsView = lazyView(() => import("./VpnTunnelsView"));
export const ModelConverterView = lazyView(
  () => import("./ModelConverterView"),
);
export const LocalModeView = lazyView(() => import("./LocalModeView"));
export const McpServerView = lazyView(() => import("./McpServerView"));
