import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import {
  LuChartNoAxesColumnIncreasing,
  LuCloud,
  LuPackageCheck,
  LuScanSearch,
  LuSparkles,
} from "react-icons/lu";
import { SiMqtt } from "react-icons/si";
import { Link } from "react-router-dom";
import FrigatePlusIcon from "@/components/icons/FrigatePlusIcon";
import ChannelIcon from "@/components/messages/ChannelIcon";
import { useRuleText } from "@/hooks/use-rule-text";
import type { Contact } from "@/lib/localMode";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { ConnectionKind, Place } from "@/types/localMode";
import type { MergedView, SettingsType } from "@/types/settings";
import { formatList } from "@/utils/stringUtil";

const ICONS: Partial<Record<ConnectionKind, IconType>> = {
  detector: LuScanSearch,
  genai: LuSparkles,
  kaggle: LuCloud,
  modal: LuCloud,
  mqtt: SiMqtt,
  analytics: LuChartNoAxesColumnIncreasing,
  version_check: LuPackageCheck,
};

/** Where it's set up. */
const PAGES: Record<ConnectionKind, SettingsType | MergedView> = {
  detector: "systemDetectorsAndModel",
  genai: "integrationGenerativeAi",
  plus: "frigateplus",
  kaggle: "systemSecondLook",
  modal: "systemModal",
  telegram: "messages",
  discord: "messages",
  slack: "messages",
  ntfy: "messages",
  webhook: "messages",
  mqtt: "systemMqtt",
  analytics: "systemTelemetry",
  push: "notifications",
  version_check: "systemTelemetry",
};

type ContactListProps = {
  contacts: Contact[];
  config: FrigateConfig;
  /** Whether these are the ones that local mode blocks. */
  isBlocked?: boolean;
};

/** Whom Frigate talks to, what for, and where that is. */
export default function ContactList({
  contacts,
  config,
  isBlocked = false,
}: ContactListProps) {
  const { name, purpose, locationText } = useContactText(config, isBlocked);

  return contacts.map((contact) => (
    <ContactRow
      key={`${contact.kind}-${contact.name}`}
      icon={<ContactIcon kind={contact.kind} />}
      title={
        <Link
          className="rounded-sm hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
          to={`/settings?page=${PAGES[contact.kind]}`}
        >
          {name(contact)}
        </Link>
      }
    >
      {purpose(contact) && <p>{purpose(contact)}</p>}
      {contact.locations.map((location) => (
        <p key={`${location.place}-${location.host}`}>
          {locationText(location)}
        </p>
      ))}
    </ContactRow>
  ));
}

type ContactRowProps = {
  icon: ReactNode;
  title: ReactNode;
  children: ReactNode;
};

export function ContactRow({ icon, title, children }: ContactRowProps) {
  return (
    <li className="flex items-start gap-3">
      <span
        aria-hidden
        className="flex size-5 shrink-0 items-center justify-center text-primary-variant [&>svg]:size-[18px]"
      >
        {icon}
      </span>
      <div className="min-w-0 flex-1 text-pretty [overflow-wrap:anywhere]">
        <div className="font-medium">{title}</div>
        <div className="text-muted-foreground">{children}</div>
      </div>
    </li>
  );
}

function ContactIcon({ kind }: { kind: ConnectionKind }) {
  switch (kind) {
    case "plus":
      return <FrigatePlusIcon className="size-5" />;
    case "telegram":
    case "discord":
    case "slack":
    case "ntfy":
    case "webhook":
    case "push":
      return <ChannelIcon channel={kind} />;
    default: {
      const Icon = ICONS[kind] ?? LuCloud;
      return <Icon />;
    }
  }
}

/** Returns functions that put a contact into words. */
function useContactText(config: FrigateConfig, isBlocked: boolean) {
  const { t } = useTranslation(["views/settings"]);
  const { channelText } = useRuleText(config);

  const name = ({ kind, name }: Contact): string => {
    switch (kind) {
      case "detector":
        return t("localMode.contact.detector.name");
      case "genai":
        return name ?? "";
      case "plus":
        return t("localMode.contact.plus.name");
      case "kaggle":
        return t("localMode.contact.kaggle.name");
      case "modal":
        return t("localMode.contact.modal.name");
      case "mqtt":
        return t("localMode.contact.mqtt.name");
      case "analytics":
        return t("localMode.contact.analytics.name");
      case "version_check":
        return t("localMode.contact.versionCheck.name");
      default:
        return channelText(kind);
    }
  };

  const purpose = ({ kind, name }: Contact): string | undefined => {
    switch (kind) {
      case "detector":
        return isBlocked
          ? t("localMode.contact.detector.without")
          : t("localMode.contact.detector.desc");
      case "genai": {
        const roles = config.genai[name ?? ""]?.roles ?? [];
        return roles.length > 0
          ? t("localMode.contact.model.desc", {
              features: formatList(
                roles.map((role) => t(`localMode.role.${role}`)),
              ),
            })
          : undefined;
      }
      case "plus":
        return t("localMode.contact.plus.desc");
      case "kaggle":
        return t("localMode.contact.kaggle.desc");
      case "modal":
        return t("localMode.contact.modal.desc");
      case "analytics":
        return t("localMode.contact.analytics.desc");
      case "push":
        return t("localMode.contact.push.desc");
      case "version_check":
        return t("localMode.contact.versionCheck.desc");
      case "mqtt":
        return undefined;
      default:
        return t("localMode.contact.messages.desc");
    }
  };

  const placeText = (place: Place, host: string | null): string => {
    if (!host) {
      return place === "home"
        ? t("localMode.place.home")
        : place === "internet"
          ? t("localMode.place.internet")
          : t("localMode.place.noAddress");
    }

    return place === "home"
      ? t("localMode.place.homeAt", { host })
      : place === "internet"
        ? t("localMode.place.internetAt", { host })
        : t("localMode.place.notFound", { host });
  };

  const locationText = ({
    accounts,
    place,
    host,
  }: Contact["locations"][number]): string =>
    accounts.length > 0
      ? t("localMode.place.accounts", {
          names: formatList(accounts),
          place: placeText(place, host),
        })
      : placeText(place, host);

  return { name, purpose, locationText };
}
