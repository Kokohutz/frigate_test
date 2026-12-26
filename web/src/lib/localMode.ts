import type { FrigateConfig } from "@/types/frigateConfig";
import type { Connection, ConnectionKind, Place } from "@/types/localMode";
import type { FrigateStats } from "@/types/stats";

type Location = { place: Place; host: string | null };

/** One of those whom Frigate talks to, as a person sees it. */
export type Contact = {
  kind: ConnectionKind;
  /** The name of an AI provider, which can be a pool of accounts. */
  name: string | null;
  /** Where it is. The accounts of a pool can be in several places. */
  locations: (Location & { accounts: string[] })[];
};

/** Tells whether local mode keeps Frigate away from its MQTT broker. */
export function isMqttBlocked(
  config?: FrigateConfig,
  stats?: FrigateStats,
): boolean {
  // else it's either connected or not
  return !!config?.local_mode && stats?.service.mqtt_connected === null;
}

/** Puts the accounts of a pool together, and those at the same place, too. */
export function toContacts(connections: Connection[]): Contact[] {
  const contacts: Contact[] = [];

  for (const { kind, name, pool, place, host } of connections) {
    const ownName = pool ?? name;
    let contact = contacts.find(
      (other) => other.kind === kind && other.name === ownName,
    );

    if (!contact) {
      contact = { kind, name: ownName, locations: [] };
      contacts.push(contact);
    }

    if (!place) {
      continue;
    }

    const accounts = pool && name ? [name] : [];
    const location = contact.locations.find(
      (other) => other.place === place && other.host === host,
    );

    if (location) {
      location.accounts.push(...accounts);
    } else {
      contact.locations.push({ place, host, accounts });
    }
  }

  return contacts;
}
