import { Button } from "@/components/ui/button";
import {
  Form,
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useTranslation } from "react-i18next";
import { useState, useCallback, useMemo, useId } from "react";
import { LuEye, LuEyeOff } from "react-icons/lu";
import useSWR from "swr";
import { FrigateConfig } from "@/types/frigateConfig";
import type { WizardFormData } from "@/types/cameraWizard";
import { toast } from "sonner";
import CameraFinder from "./CameraFinder";
import { readAddress } from "@/lib/cameraFinder";
import type { FoundCamera } from "@/types/cameraFinder";
import CameraNetworkSection from "@/components/settings/vpn/CameraNetworkSection";
import {
  apiErrorMessage,
  ensureTunnelUp,
  streamEndpoint,
} from "@/utils/vpnUtil";

/** How somebody has logged in to another camera. */
export type CameraLogin = {
  camera: string;
  username: string;
  password: string;
};

type Step1NameCameraProps = {
  wizardData: Partial<WizardFormData>;
  onNext: (data?: Partial<WizardFormData>) => void;
  onCancel: () => void;
  /** Most people use the same one for all of their cameras. */
  lastLogin?: CameraLogin;
};

export default function Step1NameCamera({
  wizardData,
  onNext,
  onCancel,
  lastLogin,
}: Step1NameCameraProps) {
  const { t } = useTranslation(["views/settings"]);
  const { data: config } = useSWR<FrigateConfig>("config");
  const formId = useId();
  const [showPassword, setShowPassword] = useState(false);
  const [make, setMake] = useState(wizardData.brandTemplate);
  const [vpnTunnel, setVpnTunnel] = useState<string | undefined>(
    wizardData.vpnTunnel,
  );
  const [connecting, setConnecting] = useState(false);
  const [networkRemote, setNetworkRemote] = useState<boolean>(
    !!wizardData.vpnTunnel,
  );

  const existingCameraNames = useMemo(() => {
    if (!config?.cameras) {
      return [];
    }
    return Object.keys(config.cameras);
  }, [config]);

  const step1FormData = z.object({
    cameraName: z
      .string()
      .min(1, t("cameraWizard.step1.errors.nameRequired"))
      .max(64, t("cameraWizard.step1.errors.nameLength"))
      .refine(
        (value) => !existingCameraNames.includes(value),
        t("cameraWizard.step1.errors.nameExists"),
      ),
    address: z
      .string()
      .refine(
        (value) => readAddress(value) !== null,
        t("cameraWizard.step1.errors.addressInvalid"),
      ),
    username: z.string().optional(),
    password: z.string().optional(),
  });

  const form = useForm<z.infer<typeof step1FormData>>({
    resolver: zodResolver(step1FormData),
    defaultValues: {
      cameraName: wizardData.cameraName || "",
      address: wizardData.address || "",
      username: wizardData.username || "",
      password: wizardData.password || "",
    },
    mode: "onChange",
  });

  const address = readAddress(form.watch("address"));
  const isContinueButtonEnabled =
    !!form.watch("cameraName").trim() && !!form.watch("address").trim();

  const chooseCamera = (camera: FoundCamera) => {
    form.setValue("address", camera.host);
    setMake(camera.make ?? undefined);
    form.clearErrors();

    // that's what is missing next
    if (!form.getValues("cameraName")) {
      form.setFocus("cameraName");
    }
  };

  const isWithoutLogin = !form.watch("username") && !form.watch("password");

  const handleContinue = useCallback(async () => {
    const isValid = await form.trigger();
    if (!isValid) {
      return;
    }
    if (vpnTunnel) {
      // The probe/snapshot in the next step needs the tunnel to be up.
      setConnecting(true);
      try {
        await ensureTunnelUp(vpnTunnel);
      } catch (err) {
        toast.error(apiErrorMessage(err, t("vpn.toast.actionFailed"), t));
        return;
      } finally {
        setConnecting(false);
      }
    }
    const data = form.getValues();
    onNext({
      ...data,
      ...readAddress(data.address),
      brandTemplate: make,
      vpnTunnel,
      // what was found for another address or login is of no use
      streams: [],
      search: undefined,
      onvif: undefined,
    });
  }, [form, make, vpnTunnel, onNext, t]);

  // where the camera most likely has its video, to see whether it can be reached
  const streamPort = streamEndpoint(
    address?.customUrl ?? `rtsp://${form.watch("address").trim()}`,
  )?.port;

  return (
    <div className="space-y-6">
      <Form {...form}>
        <form
          id={formId}
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void handleContinue();
          }}
        >
          {!(networkRemote && !vpnTunnel) && (
            <CameraFinder
              key={vpnTunnel}
              chosen={address?.host}
              tunnel={vpnTunnel}
              onChoose={chooseCamera}
            />
          )}

          <FormField
            control={form.control}
            name="cameraName"
            render={({ field }) => (
              <FormItem>
                <FormLabel className="text-primary-variant">
                  {t("cameraWizard.step1.cameraName")}
                </FormLabel>
                <FormControl>
                  <Input
                    className="h-8"
                    placeholder={t("cameraWizard.step1.cameraNamePlaceholder")}
                    {...field}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <div className="space-y-4">
            <FormField
              control={form.control}
              name="address"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-primary-variant">
                    {t("cameraWizard.step1.address")}
                  </FormLabel>
                  <FormControl>
                    <Input
                      className="h-8"
                      placeholder="192.168.1.100"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      {...field}
                      onChange={(event) => {
                        field.onChange(event);
                        // that was the make of another camera
                        setMake(undefined);
                      }}
                    />
                  </FormControl>
                  <FormDescription className="text-pretty">
                    {t("cameraWizard.step1.addressDescription")}
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="username"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-primary-variant">
                    {t("cameraWizard.step1.username")}
                  </FormLabel>
                  <FormControl>
                    <Input
                      className="h-8"
                      placeholder={t("cameraWizard.step1.usernamePlaceholder")}
                      {...field}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="password"
              render={({ field }) => (
                <FormItem>
                  <FormLabel className="text-primary-variant">
                    {t("cameraWizard.step1.password")}
                  </FormLabel>
                  <FormControl>
                    <div className="relative">
                      <Input
                        className="h-8 pr-10"
                        type={showPassword ? "text" : "password"}
                        placeholder={t(
                          "cameraWizard.step1.passwordPlaceholder",
                        )}
                        {...field}
                      />
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="absolute right-0 top-0 h-full px-3 py-2 hover:bg-transparent"
                        aria-label={t(
                          showPassword
                            ? "cameraWizard.step1.hidePassword"
                            : "cameraWizard.step1.showPassword",
                        )}
                        onClick={() => setShowPassword(!showPassword)}
                      >
                        {showPassword ? (
                          <LuEyeOff className="size-4" />
                        ) : (
                          <LuEye className="size-4" />
                        )}
                      </Button>
                    </div>
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            {lastLogin && isWithoutLogin && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-auto min-h-8 max-w-full whitespace-normal py-1.5 [overflow-wrap:anywhere]"
                onClick={() => {
                  form.setValue("username", lastLogin.username);
                  form.setValue("password", lastLogin.password);
                }}
              >
                {t("cameraWizard.finder.sameLogin", {
                  camera: lastLogin.camera,
                })}
              </Button>
            )}
          </div>

          <CameraNetworkSection
            value={vpnTunnel}
            onChange={setVpnTunnel}
            onModeChange={setNetworkRemote}
            host={address?.host}
            testPort={streamPort ?? 554}
            testProtocol="stream"
          />
        </form>
      </Form>

      <div className="flex flex-col-reverse gap-2 pt-3 sm:flex-row sm:justify-end">
        <Button type="button" onClick={onCancel} className="sm:flex-1">
          {t("button.cancel", { ns: "common" })}
        </Button>
        <Button
          type="submit"
          form={formId}
          disabled={
            !isContinueButtonEnabled ||
            connecting ||
            (networkRemote && !vpnTunnel)
          }
          variant="select"
          className="flex items-center justify-center gap-2 sm:flex-1"
        >
          {t("button.continue", { ns: "common" })}
        </Button>
      </div>
    </div>
  );
}
