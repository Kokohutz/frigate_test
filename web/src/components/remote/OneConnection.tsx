import axios, { isAxiosError } from "axios";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { useSWRConfig } from "swr";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";

type OneConnectionProps = { camera: string; name: string };

/** Lets recording, detecting and watching share one connection to a camera. */
export default function OneConnection({ camera, name }: OneConnectionProps) {
  const { t } = useTranslation(["components/camera", "common"]);
  const { mutate } = useSWRConfig();
  const [isTrying, setIsTrying] = useState(false);

  const share = async () => {
    setIsTrying(true);

    try {
      await axios.post(`${camera}/one_connection`);
      await Promise.all([
        mutate("config"),
        mutate(
          (key) => typeof key === "string" && key.startsWith("go2rtc/streams/"),
        ),
      ]);
      toast.success(t("connection.done", { camera: name }), {
        position: "top-center",
      });
    } catch (error) {
      const answer = isAxiosError(error) ? error.response?.data : null;
      toast.error(
        answer?.code === "no_video"
          ? t("connection.noVideo")
          : t("toast.save.error.title", {
              ns: "common",
              errorMessage: answer?.message ?? String(error),
            }),
        { position: "top-center" },
      );
    } finally {
      setIsTrying(false);
    }
  };

  return (
    <Button
      size="sm"
      disabled={isTrying}
      aria-label={t("connection.shareOf", { camera: name })}
      onClick={() => void share()}
    >
      {isTrying && <ActivityIndicator className="mr-2" size={16} />}
      {isTrying ? t("connection.trying") : t("connection.share")}
    </Button>
  );
}
