import Providers from "@/context/providers";
import { BrowserRouter, Routes, Route, useMatch } from "react-router-dom";
import Wrapper from "@/components/Wrapper";
import Sidebar from "@/components/navigation/Sidebar";
import CommandMenu from "@/components/menu/CommandMenu";

import { isDesktop, isIOS, isMobile } from "react-device-detect";
import Statusbar from "./components/Statusbar";
import Bottombar from "./components/navigation/Bottombar";
import { useContext, useEffect, useState } from "react";
import { Redirect } from "./components/navigation/Redirect";
import { cn } from "./lib/utils";
import { lazy } from "./lib/lazy";
import { isPWA } from "./utils/isPWA";
import ProtectedRoute from "@/components/auth/ProtectedRoute";
import useSWR from "swr";
import { FrigateConfig } from "./types/frigateConfig";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { isRedirectingToLogin } from "@/api/auth-redirect";
import { AuthContext } from "@/context/auth-context";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { isSetupDismissed } from "@/utils/setupWizard";
import { ChromeErrorBoundary, LazyPage } from "@/components/ErrorBoundaries";
import OutdatedPage from "@/components/OutdatedPage";
import ServerHelper from "@/components/detection/ServerHelper";
import GpuHelpDialog from "@/components/gpu/GpuHelpDialog";

const Live = lazy(() => import("@/pages/Live"));
const Events = lazy(() => import("@/pages/Events"));
const Explore = lazy(() => import("@/pages/Explore"));
const Exports = lazy(() => import("@/pages/Exports"));
const ConfigEditor = lazy(() => import("@/pages/ConfigEditor"));
const System = lazy(() => import("@/pages/System"));
const Settings = lazy(() => import("@/pages/Settings"));
const UIPlayground = lazy(() => import("@/pages/UIPlayground"));
const FaceLibrary = lazy(() => import("@/pages/FaceLibrary"));
const Classification = lazy(() => import("@/pages/ClassificationModel"));
const Chat = lazy(() => import("@/pages/Chat"));
const Logs = lazy(() => import("@/pages/Logs"));
const AccessDenied = lazy(() => import("@/pages/AccessDenied"));
const Replay = lazy(() => import("@/pages/Replay"));
const Pipeline = lazy(() => import("@/pages/Pipeline"));
const LicensePlates = lazy(() => import("@/views/LicensePlatesView"));
const FederatedDashboard = lazy(() => import("@/views/FederatedDashboard"));
const SetupWizard = lazy(() => import("@/pages/SetupWizard"));
const Guides = lazy(() => import("@/pages/Guides"));
const AutoView = lazy(() => import("@/pages/AutoView"));
const Paths = lazy(() => import("@/pages/Paths"));
const People = lazy(() => import("@/pages/People"));
const Moment = lazy(() => import("@/pages/Moment"));

function App() {
  return (
    <Providers>
      <BrowserRouter basename={window.baseUrl} useTransitions={false}>
        <Wrapper>
          <AppView />
        </Wrapper>
      </BrowserRouter>
    </Providers>
  );
}

// a config hook above ApiProvider has no fetcher, and SWR can pick it to
// refetch after a save, which then never reaches the server
function AppView() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  return config?.safe_mode ? <SafeAppView /> : <DefaultAppView />;
}

function DefaultAppView() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  // decided once per load: adding the first camera part way through the
  // wizard must not pull the wizard out from under the user
  const [showWizard, setShowWizard] = useState<boolean>();
  const { auth } = useContext(AuthContext);
  const isAdmin = useIsAdmin();
  // the auto view needs the whole screen
  const hasNavigation = !useMatch("/auto-view");

  useEffect(() => {
    // every step writes through admin only endpoints, and the role isn't
    // known until the profile resolves
    if (config && !auth.isLoading && showWizard === undefined) {
      setShowWizard(
        isAdmin &&
          Object.keys(config.cameras ?? {}).length === 0 &&
          !isSetupDismissed(),
      );
    }
  }, [config, auth.isLoading, isAdmin, showWizard]);

  // Compute required roles for main routes, ensuring we have config first
  // to prevent race condition where custom roles are temporarily unavailable
  const mainRouteRoles = config?.auth?.roles
    ? Object.keys(config.auth.roles)
    : undefined;

  // Show loading indicator during redirect to prevent React from attempting to render
  // lazy components, which would cause error #426 (suspension during synchronous navigation)
  if (isRedirectingToLogin()) {
    return (
      <div className="size-full overflow-hidden">
        <ActivityIndicator className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2" />
      </div>
    );
  }

  // Show setup wizard for first-time users
  if (showWizard) {
    return (
      <div className="size-full overflow-hidden">
        <LazyPage
          fallback={
            <ActivityIndicator className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2" />
          }
        >
          <SetupWizard />
        </LazyPage>
      </div>
    );
  }

  return (
    <div className="size-full overflow-hidden">
      <ChromeErrorBoundary>
        {isDesktop && hasNavigation && <Sidebar />}
      </ChromeErrorBoundary>
      <ChromeErrorBoundary>
        {isDesktop && hasNavigation && <Statusbar />}
      </ChromeErrorBoundary>
      <ChromeErrorBoundary>{isDesktop && <CommandMenu />}</ChromeErrorBoundary>
      <ChromeErrorBoundary>
        {isMobile && hasNavigation && <Bottombar />}
      </ChromeErrorBoundary>
      <ChromeErrorBoundary>
        <ServerHelper />
      </ChromeErrorBoundary>
      <ChromeErrorBoundary>
        <GpuHelpDialog />
      </ChromeErrorBoundary>
      {/* the auto view reloads by itself */}
      <ChromeErrorBoundary>
        {hasNavigation && <OutdatedPage />}
      </ChromeErrorBoundary>
      {isIOS && isPWA && (
        // iOS 26+ blurs the top of a Home Screen web app unless an opaque,
        // fixed, full-width box sits under the status bar
        <div
          className={cn(
            "pointer-events-none fixed inset-x-0 top-0 z-50 h-2 landscape:hidden",
            hasNavigation ? "bg-background" : "bg-black",
          )}
        />
      )}
      <div
        id="pageRoot"
        className={cn(
          "absolute right-0 top-0 overflow-hidden",
          !hasNavigation
            ? "bottom-0 left-0"
            : isMobile
              ? isPWA
                ? "bottom-[calc(3rem+env(safe-area-inset-bottom))] left-0 pt-[env(safe-area-inset-top)] md:bottom-[calc(4rem+env(safe-area-inset-bottom))] landscape:pl-[env(safe-area-inset-left)] landscape:pr-[env(safe-area-inset-right)]"
                : "bottom-12 left-0 md:bottom-16"
              : "bottom-8 left-[52px]",
        )}
      >
        <LazyPage
          fallback={
            <ActivityIndicator className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2" />
          }
        >
          <Routes>
            <Route element={<ProtectedRoute requiredRoles={mainRouteRoles} />}>
              <Route index element={<Live />} />
              <Route path="/review" element={<Events />} />
              <Route path="/explore" element={<Explore />} />
              <Route path="/export" element={<Exports />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="/guides/:slug?" element={<Guides />} />
              <Route path="/auto-view" element={<AutoView />} />
              <Route path="/paths" element={<Paths />} />
              <Route path="/people" element={<People />} />
              <Route path="/moment" element={<Moment />} />
            </Route>
            <Route element={<ProtectedRoute requiredRoles={["admin"]} />}>
              <Route path="/system" element={<System />} />
              <Route path="/config" element={<ConfigEditor />} />
              <Route path="/logs" element={<Logs />} />
              <Route path="/faces" element={<FaceLibrary />} />
              <Route path="/classification" element={<Classification />} />
              <Route path="/chat" element={<Chat />} />
              <Route path="/pipeline" element={<Pipeline />} />
              <Route path="/playground" element={<UIPlayground />} />{" "}
              <Route path="/replay" element={<Replay />} />{" "}
              <Route path="/license-plates" element={<LicensePlates />} />
              <Route path="/federation" element={<FederatedDashboard />} />
            </Route>
            <Route path="/unauthorized" element={<AccessDenied />} />
            <Route path="*" element={<Redirect to="/" />} />
          </Routes>
        </LazyPage>
      </div>
    </div>
  );
}

function SafeAppView() {
  return (
    <div className="size-full overflow-hidden">
      <div
        id="pageRoot"
        className={cn("absolute bottom-0 left-0 right-0 top-0 overflow-hidden")}
      >
        <LazyPage>
          <ConfigEditor />
        </LazyPage>
      </div>
    </div>
  );
}

export default App;
