import { useCallback, useEffect, useState } from "react";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import SettingsPage from "@/components/settings/SettingsPage";
import { Fingerprint, Plus, Trash2 } from "lucide-react";
import { arrayBufferToBase64url, base64urlToUint8Array } from "@/lib/webauthn";

type PasskeyCredential = {
  id: string;
  name: string;
  created_at: string;
  last_used?: string;
};

function formatDate(iso?: string) {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

export default function WebAuthnSettings() {
  const { t } = useTranslation(["views/settings"]);

  useEffect(() => {
    document.title = t("documentTitle.passkeys");
  }, [t]);

  const {
    data: credentials,
    mutate,
    isLoading,
  } = useSWR<PasskeyCredential[]>("auth/webauthn/credentials");
  const [enrolling, setEnrolling] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<PasskeyCredential | null>(
    null,
  );

  const isSupported =
    typeof window !== "undefined" && !!window.PublicKeyCredential;

  const handleEnroll = useCallback(async () => {
    if (!isSupported) return;
    setEnrolling(true);
    try {
      // Step 1: Begin registration
      const beginResp = await axios.post<{
        challenge: string;
        rp: { name: string; id?: string };
        user: { id: string; name: string; displayName: string };
        pubKeyCredParams: { alg: number; type: string }[];
        timeout?: number;
        excludeCredentials?: { id: string; type: string }[];
        authenticatorSelection?: {
          authenticatorAttachment?: string;
          residentKey?: string;
          requireResidentKey?: boolean;
          userVerification?: string;
        };
        attestation?: string;
      }>("auth/webauthn/register/begin");

      const opts = beginResp.data;

      // Build PublicKeyCredentialCreationOptions
      const createOptions: PublicKeyCredentialCreationOptions = {
        challenge: base64urlToUint8Array(opts.challenge).buffer as ArrayBuffer,
        rp: { name: opts.rp.name, id: opts.rp.id },
        user: {
          id: base64urlToUint8Array(opts.user.id).buffer as ArrayBuffer,
          name: opts.user.name,
          displayName: opts.user.displayName,
        },
        pubKeyCredParams: opts.pubKeyCredParams.map((p) => ({
          alg: p.alg,
          type: p.type as PublicKeyCredentialType,
        })),
        timeout: opts.timeout ?? 60000,
        excludeCredentials: opts.excludeCredentials?.map((c) => ({
          id: base64urlToUint8Array(c.id).buffer as ArrayBuffer,
          type: c.type as PublicKeyCredentialType,
        })),
        authenticatorSelection: opts.authenticatorSelection
          ? {
              authenticatorAttachment: opts.authenticatorSelection
                .authenticatorAttachment as AuthenticatorAttachment | undefined,
              residentKey: opts.authenticatorSelection.residentKey as
                ResidentKeyRequirement | undefined,
              requireResidentKey:
                opts.authenticatorSelection.requireResidentKey,
              userVerification: opts.authenticatorSelection.userVerification as
                UserVerificationRequirement | undefined,
            }
          : undefined,
        attestation:
          (opts.attestation as AttestationConveyancePreference) ?? "none",
      };

      // Step 2: Call WebAuthn API
      const credential = (await navigator.credentials.create({
        publicKey: createOptions,
      })) as PublicKeyCredential | null;

      if (!credential) {
        toast.error(t("passkeys.toast.cancelled"), { position: "top-center" });
        return;
      }

      const response = credential.response as AuthenticatorAttestationResponse;

      // Step 3: Complete registration
      await axios.post("auth/webauthn/register/complete", {
        id: credential.id,
        rawId: arrayBufferToBase64url(credential.rawId),
        type: credential.type,
        response: {
          clientDataJSON: arrayBufferToBase64url(response.clientDataJSON),
          attestationObject: arrayBufferToBase64url(response.attestationObject),
        },
      });

      await mutate();
      toast.success(t("passkeys.toast.registered"), {
        position: "top-center",
      });
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "NotAllowedError") {
        toast.error(t("passkeys.toast.cancelled"), {
          position: "top-center",
        });
      } else {
        // FastAPI HTTPException errors carry the reason in `detail`
        const data = (
          err as {
            response?: { data?: { message?: string; detail?: unknown } };
          }
        )?.response?.data;
        const msg =
          data?.message ??
          (typeof data?.detail === "string" ? data.detail : undefined) ??
          t("passkeys.toast.unknownError");
        toast.error(t("passkeys.toast.registerFailed", { error: msg }), {
          position: "top-center",
        });
      }
    } finally {
      setEnrolling(false);
    }
  }, [isSupported, mutate, t]);

  const handleDelete = useCallback(
    async (id: string) => {
      setDeleting(id);
      try {
        await axios.delete(`auth/webauthn/credentials/${id}`);
        await mutate();
        toast.success(t("passkeys.toast.removed"), { position: "top-center" });
      } catch {
        toast.error(t("passkeys.toast.removeFailed"), {
          position: "top-center",
        });
      } finally {
        setDeleting(null);
      }
    },
    [mutate, t],
  );

  const addButton = (
    <Button
      variant="default"
      className="flex items-center gap-2"
      onClick={handleEnroll}
      disabled={enrolling || !isSupported}
    >
      {enrolling ? (
        <ActivityIndicator className="size-4" />
      ) : (
        <Plus className="size-4" />
      )}
      {enrolling ? t("passkeys.registering") : t("passkeys.add")}
    </Button>
  );

  return (
    <SettingsPage
      title={t("passkeys.title")}
      description={t("passkeys.desc")}
      actions={credentials && credentials.length > 0 ? addButton : undefined}
    >
      {!isSupported ? (
        <div className="flex items-start gap-3 rounded-lg bg-secondary p-4">
          <Fingerprint className="mt-0.5 size-5 shrink-0 text-muted-foreground" />
          <div>
            <p className="text-sm font-medium">
              {t("passkeys.unsupported.title")}
            </p>
            <p className="text-sm text-muted-foreground">
              {t("passkeys.unsupported.desc")}
            </p>
          </div>
        </div>
      ) : isLoading ? (
        <div className="flex justify-center py-6">
          <ActivityIndicator />
        </div>
      ) : credentials && credentials.length > 0 ? (
        <div className="overflow-hidden rounded-lg border border-border bg-background_alt">
          <Table>
            <TableHeader className="bg-muted/50">
              <TableRow>
                <TableHead>{t("passkeys.table.name")}</TableHead>
                <TableHead className="hidden sm:table-cell">
                  {t("passkeys.table.registered")}
                </TableHead>
                <TableHead className="hidden sm:table-cell">
                  {t("passkeys.table.lastUsed")}
                </TableHead>
                <TableHead className="text-right">
                  {t("passkeys.table.actions")}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {credentials.map((cred) => (
                <TableRow key={cred.id}>
                  <TableCell>
                    <div className="flex items-start gap-2">
                      <Fingerprint className="mt-0.5 size-4 shrink-0 text-primary" />
                      <div className="min-w-0">
                        <div className="font-medium">
                          {cred.name || t("passkeys.unnamed")}
                        </div>
                        {/* dates fold under the name where the columns are hidden */}
                        <div className="text-xs text-muted-foreground sm:hidden">
                          {t("passkeys.registeredOn", {
                            date: formatDate(cred.created_at),
                          })}
                          {" · "}
                          {cred.last_used
                            ? t("passkeys.lastUsedOn", {
                                date: formatDate(cred.last_used),
                              })
                            : t("passkeys.neverUsed")}
                        </div>
                      </div>
                    </div>
                  </TableCell>
                  <TableCell className="hidden text-sm text-muted-foreground sm:table-cell">
                    {formatDate(cred.created_at)}
                  </TableCell>
                  <TableCell className="hidden text-sm text-muted-foreground sm:table-cell">
                    {cred.last_used
                      ? formatDate(cred.last_used)
                      : t("passkeys.neverUsed")}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button
                      size="sm"
                      variant="destructive"
                      className="h-8 px-2"
                      aria-label={t("passkeys.remove")}
                      onClick={() => setPendingDelete(cred)}
                      disabled={deleting === cred.id}
                    >
                      {deleting === cred.id ? (
                        <ActivityIndicator className="size-3.5" />
                      ) : (
                        <Trash2 className="size-3.5" />
                      )}
                      <span className="ml-1.5 hidden sm:inline-block">
                        {t("passkeys.remove")}
                      </span>
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <div className="flex flex-col items-center gap-3 rounded-lg bg-secondary px-4 py-10 text-center">
          <Fingerprint className="size-8 text-muted-foreground" />
          <div>
            <p className="text-sm font-medium">{t("passkeys.empty.title")}</p>
            <p className="mx-auto max-w-sm text-sm text-muted-foreground">
              {t("passkeys.empty.desc")}
            </p>
          </div>
          {addButton}
        </div>
      )}

      <AlertDialog
        open={!!pendingDelete}
        onOpenChange={(open) => !open && setPendingDelete(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("passkeys.confirmRemove.title")}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t("passkeys.confirmRemove.desc", {
                name: pendingDelete?.name || t("passkeys.unnamed"),
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {t("button.cancel", { ns: "common" })}
            </AlertDialogCancel>
            <AlertDialogAction
              className={buttonVariants({ variant: "destructive" })}
              onClick={() => {
                if (pendingDelete) handleDelete(pendingDelete.id);
                setPendingDelete(null);
              }}
            >
              {t("passkeys.remove")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsPage>
  );
}
