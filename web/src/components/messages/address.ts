/** The field where the address of Frigate is entered. */
export const ADDRESS_ID = "messages-address";

/** Get the address of this page, unless no other device would get anywhere with it. */
export function getOwnAddress(): string | null {
  const { hostname, origin } = window.location;
  return ["localhost", "127.0.0.1", "[::1]"].includes(hostname) ? null : origin;
}
