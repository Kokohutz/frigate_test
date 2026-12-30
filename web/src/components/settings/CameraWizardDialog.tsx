import StepIndicator from "@/components/indicators/StepIndicator";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { escapeLogin, isShared } from "@/utils/cameraConnections";
import { useTranslation } from "react-i18next";
import { useCallback, useState, useEffect, useReducer } from "react";
import { toast } from "sonner";
import useSWR from "swr";
import axios from "axios";
import Step1NameCamera, {
  type CameraLogin,
} from "@/components/settings/wizard/Step1NameCamera";
import Step2FindStreams from "@/components/settings/wizard/Step2FindStreams";
import Step3StreamConfig from "@/components/settings/wizard/Step3StreamConfig";
import Step4Validation from "@/components/settings/wizard/Step4Validation";
import type {
  WizardFormData,
  CameraConfigData,
  ConfigSetBody,
} from "@/types/cameraWizard";
import {
  processCameraName,
  calculateDetectDimensions,
  hevcRecordingStreamId,
} from "@/utils/cameraUtil";
import { cn } from "@/lib/utils";
import { useMarkAsAdded } from "@/hooks/use-found-cameras";
import { streamEndpoint } from "@/utils/vpnUtil";

type WizardState = {
  wizardData: Partial<WizardFormData>;
  shouldNavigateNext: boolean;
};

type WizardAction =
  | { type: "UPDATE_DATA"; payload: Partial<WizardFormData> }
  | { type: "UPDATE_AND_NEXT"; payload: Partial<WizardFormData> }
  | { type: "RESET_NAVIGATE" }
  | { type: "RESET_ALL" };

const wizardReducer = (
  state: WizardState,
  action: WizardAction,
): WizardState => {
  switch (action.type) {
    case "UPDATE_DATA":
      return {
        ...state,
        wizardData: { ...state.wizardData, ...action.payload },
      };
    case "UPDATE_AND_NEXT":
      return {
        wizardData: { ...state.wizardData, ...action.payload },
        shouldNavigateNext: true,
      };
    case "RESET_NAVIGATE":
      return { ...state, shouldNavigateNext: false };
    case "RESET_ALL":
      return {
        wizardData: { streams: [] },
        shouldNavigateNext: false,
      };
    default:
      return state;
  }
};

const STEPS = [
  "cameraWizard.steps.nameAndConnection",
  "cameraWizard.steps.findStreams",
  "cameraWizard.steps.streamConfiguration",
  "cameraWizard.steps.validationAndTesting",
];

type CameraWizardDialogProps = {
  open: boolean;
  onClose: () => void;
  // lets callers reuse what was probed here instead of probing again
  onCameraAdded?: (camera: { name: string; detectCodec?: string }) => void;
};

export default function CameraWizardDialog({
  open,
  onClose,
  onCameraAdded,
}: CameraWizardDialogProps) {
  const { t } = useTranslation(["views/settings"]);
  const { mutate: updateConfig } = useSWR("config");
  const [currentStep, setCurrentStep] = useState(0);
  const [isLoading, setIsLoading] = useState(false);
  // only here, and only until the page is left
  const [lastLogin, setLastLogin] = useState<CameraLogin>();
  const markAsAdded = useMarkAsAdded();
  const [state, dispatch] = useReducer(wizardReducer, {
    wizardData: { streams: [] },
    shouldNavigateNext: false,
  });

  // Reset wizard when opened
  useEffect(() => {
    if (open) {
      setCurrentStep(0);
      dispatch({ type: "RESET_ALL" });
    }
  }, [open]);

  const handleClose = useCallback(() => {
    setCurrentStep(0);
    dispatch({ type: "RESET_ALL" });
    onClose();
  }, [onClose]);

  const onUpdate = useCallback((data: Partial<WizardFormData>) => {
    dispatch({ type: "UPDATE_DATA", payload: data });
  }, []);

  const canProceedToNext = useCallback((): boolean => {
    switch (currentStep) {
      case 0:
        // Step 1: Can proceed if camera name is set
        return !!state.wizardData.cameraName;
      case 1:
        // Step 2: Can proceed if at least one stream exists (from probe or manual test)
        return (state.wizardData.streams?.length ?? 0) > 0;
      case 2: {
        // Step 3: requires a detect stream; if PTZ is enabled, also require
        // ONVIF host + port (fields are pre-filled but the user may clear them)
        const hasDetect = !!(
          state.wizardData.streams?.some((stream) =>
            stream.roles.includes("detect"),
          ) ?? false
        );
        const onvif = state.wizardData.onvif;
        const onvifOk =
          !onvif?.enabled || (!!onvif.host?.trim() && !!onvif.port);
        return hasDetect && onvifOk;
      }
      case 3:
        // Step 4: Always can proceed from final step (save will be handled there)
        return true;
      default:
        return false;
    }
  }, [currentStep, state.wizardData]);

  const handleNext = useCallback(
    (data?: Partial<WizardFormData>) => {
      if (data) {
        // Atomic update and navigate
        dispatch({ type: "UPDATE_AND_NEXT", payload: data });
      } else {
        // Just navigate
        if (currentStep < STEPS.length - 1 && canProceedToNext()) {
          setCurrentStep((s) => s + 1);
        }
      }
    },
    [currentStep, canProceedToNext],
  );

  const handleBack = () => {
    if (currentStep > 0) {
      setCurrentStep(currentStep - 1);
    }
  };

  // Handle navigation after atomic update
  useEffect(() => {
    if (state.shouldNavigateNext) {
      if (currentStep < STEPS.length - 1 && canProceedToNext()) {
        setCurrentStep((s) => s + 1);
      }
      dispatch({ type: "RESET_NAVIGATE" });
    }
  }, [state.shouldNavigateNext, currentStep, canProceedToNext]);

  // Handle wizard save
  const handleSave = useCallback(
    (wizardData: WizardFormData) => {
      if (!wizardData.cameraName || !wizardData.streams) {
        toast.error("Invalid wizard data");
        return;
      }

      setIsLoading(true);

      // Process camera name and friendly name
      const { finalCameraName, friendlyName } = processCameraName(
        wizardData.cameraName,
      );

      const isSingle = wizardData.streams.length === 1;
      const streamNameOf = (index: number) =>
        isSingle ? finalCameraName : `${finalCameraName}_${index + 1}`;

      // re-checked here: roles and codecs may have changed since it was set
      const appleCompatibility =
        !!wizardData.appleCompatibility &&
        !!hevcRecordingStreamId(wizardData.streams);

      // Convert wizard data to Frigate config format
      const configData: CameraConfigData = {
        cameras: {
          [finalCameraName]: {
            enabled: true,
            ...(friendlyName && { friendly_name: friendlyName }),
            ffmpeg: {
              ...(appleCompatibility && { apple_compatibility: true }),
              inputs: wizardData.streams.map((stream, index) => {
                if (isShared(stream)) {
                  return {
                    path: `rtsp://127.0.0.1:8554/${streamNameOf(index)}`,
                    input_args: "preset-rtsp-restream",
                    roles: stream.roles,
                  };
                } else {
                  return {
                    path: stream.url,
                    roles: stream.roles,
                  };
                }
              }),
            },
          },
        },
      };

      // Calculate detect dimensions from the detect stream's probed resolution
      const detectStream = wizardData.streams.find((stream) =>
        stream.roles.includes("detect"),
      );
      if (detectStream?.testResult?.resolution) {
        const [streamWidth, streamHeight] = detectStream.testResult.resolution
          .split("x")
          .map(Number);
        if (streamWidth > 0 && streamHeight > 0) {
          const detectDimensions = calculateDetectDimensions(
            streamWidth,
            streamHeight,
          );
          if (detectDimensions) {
            configData.cameras[finalCameraName].detect = detectDimensions;
          }
        }
      }

      // Add live.streams configuration for go2rtc streams
      if (wizardData.streams && wizardData.streams.length > 0) {
        configData.cameras[finalCameraName].live = {
          streams: {},
        };
        wizardData.streams.forEach((_, index) => {
          configData.cameras[finalCameraName].live!.streams[
            `Stream ${index + 1}`
          ] = streamNameOf(index);
        });
      }

      // Write the ONVIF section when PTZ controls are enabled
      if (wizardData.onvif?.enabled && wizardData.onvif.host.trim()) {
        configData.cameras[finalCameraName].onvif = {
          host: wizardData.onvif.host.trim(),
          port: wizardData.onvif.port,
          ...(wizardData.onvif.user?.trim() && {
            user: wizardData.onvif.user.trim(),
          }),
          ...(wizardData.onvif.password && {
            password: wizardData.onvif.password,
          }),
        };
      }

      const go2rtcStreams = Object.fromEntries(
        wizardData.streams.map((stream, index) => {
          const streamUrl = stream.useFfmpeg
            ? `ffmpeg:${stream.url}`
            : escapeLogin(stream.url);
          return [
            streamNameOf(index),
            // watching alone doesn't keep others from using the speaker
            wizardData.hasBackchannel
              ? [`${streamUrl}#backchannel=0`, streamUrl]
              : [streamUrl],
          ];
        }),
      );

      const requestBody: ConfigSetBody = {
        requires_restart: 1,
        config_data: { ...configData, go2rtc: { streams: go2rtcStreams } },
        update_topic: `config/cameras/${finalCameraName}/add`,
      };

      // The running go2rtc has to know the streams before the camera asks for them. If it
      // doesn't answer, it reads them from the config after a restart.
      const tellGo2rtc = Object.entries(go2rtcStreams).map(([name, sources]) =>
        axios.put(
          `go2rtc/streams/${name}?${new URLSearchParams(
            sources.map((source) => ["src", source]),
          )}`,
        ),
      );

      Promise.allSettled(tellGo2rtc)
        .then(() => axios.put("config/set", requestBody))
        .then((response) => {
          if (response.status === 200) {
            onCameraAdded?.({
              name: finalCameraName,
              detectCodec: wizardData.streams?.find((stream) =>
                stream.roles.includes("detect"),
              )?.testResult?.videoCodec,
            });

            const host =
              streamEndpoint(wizardData.streams?.[0]?.url)?.host ??
              wizardData.host;

            if (host) {
              markAsAdded(host, finalCameraName);
            }

            if (wizardData.username && wizardData.password) {
              setLastLogin({
                camera: friendlyName || finalCameraName,
                username: wizardData.username,
                password: wizardData.password,
              });
            }

            toast.success(
              t("cameraWizard.save.success", {
                cameraName: friendlyName || finalCameraName,
              }),
              { position: "top-center" },
            );
            updateConfig();
            onClose();
          } else {
            throw new Error(response.statusText);
          }
        })
        .catch((error) => {
          const apiError = error as {
            response?: { data?: { message?: string; detail?: string } };
            message?: string;
          };
          const errorMessage =
            apiError.response?.data?.message ||
            apiError.response?.data?.detail ||
            apiError.message ||
            "Unknown error";

          toast.error(
            t("toast.save.error.title", {
              errorMessage,
              ns: "common",
            }),
            { position: "top-center" },
          );
        })
        .finally(() => {
          setIsLoading(false);
        });
    },
    [updateConfig, t, onClose, onCameraAdded, markAsAdded],
  );

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent
        className={cn(
          "scrollbar-container max-h-[90dvh] max-w-3xl overflow-y-auto",
        )}
        onInteractOutside={(e) => {
          e.preventDefault();
        }}
      >
        <StepIndicator
          steps={STEPS}
          currentStep={currentStep}
          variant="dots"
          className="mb-4 justify-start"
        />
        <DialogHeader>
          <DialogTitle>{t("cameraWizard.title")}</DialogTitle>
          {currentStep === 0 && (
            <DialogDescription>
              {t("cameraWizard.description")}
            </DialogDescription>
          )}
        </DialogHeader>

        {currentStep > 0 && state.wizardData.cameraName && (
          <div className="text-center text-primary-variant md:text-start">
            {state.wizardData.cameraName}
          </div>
        )}

        <div className="pb-4">
          <div className="size-full">
            {currentStep === 0 && (
              <Step1NameCamera
                wizardData={state.wizardData}
                onNext={handleNext}
                onCancel={handleClose}
                lastLogin={lastLogin}
              />
            )}
            {currentStep === 1 && (
              <Step2FindStreams
                wizardData={state.wizardData}
                onUpdate={onUpdate}
                onNext={handleNext}
                onBack={handleBack}
              />
            )}
            {currentStep === 2 && (
              <Step3StreamConfig
                wizardData={state.wizardData}
                onUpdate={onUpdate}
                onBack={handleBack}
                onNext={handleNext}
                canProceed={canProceedToNext()}
              />
            )}
            {currentStep === 3 && (
              <Step4Validation
                wizardData={state.wizardData}
                onUpdate={onUpdate}
                onSave={handleSave}
                onBack={handleBack}
                isLoading={isLoading}
              />
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
