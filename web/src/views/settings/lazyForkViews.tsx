/**
 * Settings views loaded on demand (mostly ones added by this fork).
 *
 * `pages/Settings.tsx` imports every view eagerly, so each one would land in
 * the Settings chunk that every settings page downloads. These views are only
 * opened occasionally, so they are split into their own chunks. Each wrapper
 * brings its own Suspense boundary, which keeps the change to the upstream
 * Settings page down to its import lines.
 */
import { ComponentProps, ComponentType, Suspense } from "react";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { lazy } from "@/lib/lazy";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function lazyView<C extends ComponentType<any>>(
  load: () => Promise<{ default: C }>,
) {
  const View = lazy(load);
  return function LazySettingsView(props: ComponentProps<C>) {
    return (
      <Suspense
        fallback={
          <div className="flex size-full items-center justify-center py-16">
            <ActivityIndicator />
          </div>
        }
      >
        <View {...props} />
      </Suspense>
    );
  };
}

export const BuilderView = lazyView(() => import("./BuilderView"));
export const AiProvidersView = lazyView(() => import("./AiProvidersView"));
export const WhoDetectsView = lazyView(() => import("./WhoDetectsView"));
export const VpnTunnelsView = lazyView(() => import("./VpnTunnelsView"));
export const ModelLibraryView = lazyView(() => import("./ModelLibraryView"));
export const LocalModeView = lazyView(() => import("./LocalModeView"));
export const McpServerView = lazyView(() => import("./McpServerView"));
export const AssistantsView = lazyView(() => import("./AssistantsView"));
export const HomeAssistantView = lazyView(() => import("./HomeAssistantView"));
export const MessagesView = lazyView(() => import("./MessagesView"));
export const RecognitionView = lazyView(() => import("./RecognitionView"));

// Upstream view, split out because its polygon editor pulls in the canvas
// library that no other settings section needs.
export const MasksAndZonesView = lazyView(() => import("./MasksAndZonesView"));
