import { useState } from "react";
import { useTranslation } from "react-i18next";
import { LuChevronDown } from "react-icons/lu";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { IpsecTunnel } from "@/types/vpn";
import Field from "./Field";
import {
  DH_GROUPS,
  IpsecValues,
  needsSharedKey,
  NEW_IPSEC,
  WEAK_DH_GROUPS,
} from "./ipsec";

/** A select can't have an empty value. */
const USUAL = "usual";

type IpsecFieldsProps = {
  /** Starts the ids of the fields, as there may be several of them on the page. */
  id: string;
  values: IpsecValues;
  /** The tunnel that's changed, whose secrets can be left as they are. */
  saved?: IpsecTunnel;
  onChange: (values: IpsecValues) => void;
};

/** Everything about an IPsec tunnel, with what only some routers need at the end. */
export default function IpsecFields({
  id,
  values,
  saved,
  onChange,
}: IpsecFieldsProps) {
  const { t } = useTranslation(["views/settings"]);
  const [isOpen, setIsOpen] = useState(() =>
    (["localId", "remoteId", "dhGroup", "pfs", "isAggressive"] as const).some(
      (key) => values[key] !== NEW_IPSEC[key],
    ),
  );
  const set = (changes: Partial<IpsecValues>) =>
    onChange({ ...values, ...changes });
  const isUser = values.signIn === "user";
  const isV1 = values.version === "ikev1";
  const kept = "••••••••";

  return (
    <div className="space-y-3">
      <Field
        id={`${id}-server`}
        label={t("vpn.ipsec.server")}
        help={t("vpn.ipsec.serverHelp")}
      >
        <Input
          id={`${id}-server`}
          className="h-8"
          placeholder="vpn.example.com"
          value={values.server}
          onChange={(e) => set({ server: e.target.value })}
        />
      </Field>

      <div className="grid gap-3 sm:grid-cols-2">
        <Field id={`${id}-version`} label={t("vpn.ipsec.version")}>
          <Select
            value={values.version}
            onValueChange={(version) =>
              set({ version: version as IpsecValues["version"] })
            }
          >
            <SelectTrigger id={`${id}-version`} className="h-8 text-left">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="ikev2">{t("vpn.ipsec.ikev2")}</SelectItem>
              <SelectItem value="ikev1">{t("vpn.ipsec.ikev1")}</SelectItem>
            </SelectContent>
          </Select>
        </Field>
        <Field id={`${id}-sign-in`} label={t("vpn.ipsec.signIn")}>
          <Select
            value={values.signIn}
            onValueChange={(signIn) =>
              set({ signIn: signIn as IpsecValues["signIn"] })
            }
          >
            <SelectTrigger id={`${id}-sign-in`} className="h-8 text-left">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="key">{t("vpn.ipsec.byKey")}</SelectItem>
              <SelectItem value="user">
                {t(isV1 ? "vpn.ipsec.byUserAndKey" : "vpn.ipsec.byUser")}
              </SelectItem>
            </SelectContent>
          </Select>
        </Field>
      </div>

      {needsSharedKey(values) && (
        <Field
          id={`${id}-key`}
          label={t("vpn.ipsec.sharedKey")}
          help={
            saved?.has_shared_key
              ? t("vpn.ipsec.keyKept")
              : t("vpn.ipsec.sharedKeyHelp")
          }
        >
          <Input
            id={`${id}-key`}
            type="password"
            className="h-8"
            autoComplete="new-password"
            placeholder={saved?.has_shared_key ? kept : undefined}
            value={values.sharedKey}
            onChange={(e) => set({ sharedKey: e.target.value })}
          />
        </Field>
      )}

      {isUser && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field id={`${id}-user`} label={t("vpn.form.username")}>
            <Input
              id={`${id}-user`}
              className="h-8"
              autoComplete="off"
              value={values.username}
              onChange={(e) => set({ username: e.target.value })}
            />
          </Field>
          <Field
            id={`${id}-password`}
            label={t("vpn.form.password")}
            help={saved?.has_password ? t("vpn.edit.passwordKept") : undefined}
          >
            <Input
              id={`${id}-password`}
              type="password"
              className="h-8"
              autoComplete="new-password"
              placeholder={saved?.has_password ? kept : undefined}
              value={values.password}
              onChange={(e) => set({ password: e.target.value })}
            />
          </Field>
        </div>
      )}

      {isUser && !isV1 && (
        <Field
          id={`${id}-ca`}
          label={t("vpn.ipsec.certificate")}
          help={
            saved?.has_ca_certificate
              ? t("vpn.ipsec.certificateKept")
              : t("vpn.ipsec.certificateHelp")
          }
        >
          <Textarea
            id={`${id}-ca`}
            className="min-h-20 bg-background font-mono text-xs"
            placeholder={
              "-----BEGIN CERTIFICATE-----\n…\n-----END CERTIFICATE-----"
            }
            value={values.caCertificate}
            onChange={(e) => set({ caCertificate: e.target.value })}
            spellCheck={false}
            autoComplete="off"
          />
        </Field>
      )}

      <Field
        id={`${id}-address`}
        label={t("vpn.ipsec.address")}
        help={t("vpn.ipsec.addressHelp")}
      >
        <Input
          id={`${id}-address`}
          className="h-8"
          placeholder={t("vpn.ipsec.addressGiven")}
          value={values.address}
          onChange={(e) => set({ address: e.target.value })}
        />
      </Field>

      <Collapsible open={isOpen} onOpenChange={setIsOpen}>
        <CollapsibleTrigger className="flex h-8 items-center gap-1.5 rounded text-sm text-muted-foreground hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected">
          <LuChevronDown
            className={cn(
              "size-4 transition-transform",
              isOpen && "rotate-180",
            )}
          />
          {t("vpn.ipsec.more")}
        </CollapsibleTrigger>
        <CollapsibleContent className="space-y-3 pt-2">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field
              id={`${id}-local-id`}
              label={t("vpn.ipsec.localId")}
              help={t("vpn.ipsec.localIdHelp")}
            >
              <Input
                id={`${id}-local-id`}
                className="h-8"
                value={values.localId}
                onChange={(e) => set({ localId: e.target.value })}
              />
            </Field>
            <Field
              id={`${id}-remote-id`}
              label={t("vpn.ipsec.remoteId")}
              help={t("vpn.ipsec.remoteIdHelp")}
            >
              <Input
                id={`${id}-remote-id`}
                className="h-8"
                value={values.remoteId}
                onChange={(e) => set({ remoteId: e.target.value })}
              />
            </Field>
          </div>
          <Field
            id={`${id}-dh`}
            label={t("vpn.ipsec.dhGroup")}
            help={t("vpn.ipsec.dhGroupHelp")}
          >
            <Select
              value={values.dhGroup || USUAL}
              onValueChange={(group) =>
                set({ dhGroup: group === USUAL ? "" : group })
              }
            >
              <SelectTrigger id={`${id}-dh`} className="h-8 text-left">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={USUAL}>
                  {t("vpn.ipsec.dhGroupUsual")}
                </SelectItem>
                {DH_GROUPS.map((group) => (
                  <SelectItem key={group} value={String(group)}>
                    {t(
                      WEAK_DH_GROUPS.includes(group)
                        ? "vpn.ipsec.dhGroupWeak"
                        : "vpn.ipsec.dhGroupNumber",
                      { group },
                    )}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>
          <div className="flex items-center justify-between gap-4">
            <Label htmlFor={`${id}-pfs`} className="text-sm">
              {t("vpn.ipsec.pfs")}
            </Label>
            <Switch
              id={`${id}-pfs`}
              checked={values.pfs}
              onCheckedChange={(pfs) => set({ pfs })}
            />
          </div>
          {isV1 && (
            <div className="flex items-center justify-between gap-4">
              <Label htmlFor={`${id}-aggressive`} className="text-sm">
                {t("vpn.ipsec.aggressive")}
              </Label>
              <Switch
                id={`${id}-aggressive`}
                checked={values.isAggressive}
                onCheckedChange={(isAggressive) => set({ isAggressive })}
              />
            </div>
          )}
        </CollapsibleContent>
      </Collapsible>
    </div>
  );
}
