import { useState } from "react";
import { Navigate, useSearchParams } from "react-router-dom";
import useSWR from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { getMomentPage, readMoment } from "@/lib/messages/moment";
import type { FrigateConfig } from "@/types/frigateConfig";

/** Where the link in a message leads: to live video or to the recording of its moment. */
export default function Moment() {
  const [params] = useSearchParams();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const allowedCameras = useAllowedCameras();
  const [now] = useState(() => Date.now() / 1000);

  if (!config) {
    return (
      <ActivityIndicator className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2" />
    );
  }

  const moment = readMoment(params);

  if (!moment) {
    return <Navigate to="/review" replace />;
  }

  const settings = allowedCameras.includes(moment.camera)
    ? config.cameras[moment.camera]
    : undefined;
  return <Navigate to={getMomentPage(moment, settings, now)} replace />;
}
