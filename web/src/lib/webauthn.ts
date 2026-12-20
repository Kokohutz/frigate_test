// Helpers for the WebAuthn (passkey) browser API. The backend speaks the
// py_webauthn JSON format, where binary fields are base64url strings.

export function base64urlToUint8Array(base64url: string): Uint8Array {
  const base64 = base64url.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64.padEnd(
    base64.length + ((4 - (base64.length % 4)) % 4),
    "=",
  );
  const binary = atob(padded);
  return new Uint8Array(binary.length).map((_, i) => binary.charCodeAt(i));
}

export function arrayBufferToBase64url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  bytes.forEach((b) => (binary += String.fromCharCode(b)));
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=/g, "");
}

export function isWebAuthnSupported(): boolean {
  return typeof window !== "undefined" && !!window.PublicKeyCredential;
}

export type PasskeyRequestOptionsJSON = {
  challenge: string;
  timeout?: number;
  rpId?: string;
  allowCredentials?: { id: string; type: string; transports?: string[] }[];
  userVerification?: string;
};

/**
 * Ask the browser for a passkey assertion and return it in the JSON form the
 * backend's /auth/webauthn/auth/complete endpoint expects. Returns null if
 * the user cancelled.
 */
export async function getPasskeyAssertion(
  opts: PasskeyRequestOptionsJSON,
): Promise<Record<string, unknown> | null> {
  const publicKey: PublicKeyCredentialRequestOptions = {
    challenge: base64urlToUint8Array(opts.challenge).buffer as ArrayBuffer,
    timeout: opts.timeout ?? 60000,
    rpId: opts.rpId,
    allowCredentials: opts.allowCredentials?.map((c) => ({
      id: base64urlToUint8Array(c.id).buffer as ArrayBuffer,
      type: c.type as PublicKeyCredentialType,
      transports: c.transports as AuthenticatorTransport[] | undefined,
    })),
    userVerification: opts.userVerification as
      UserVerificationRequirement | undefined,
  };

  const credential = (await navigator.credentials.get({
    publicKey,
  })) as PublicKeyCredential | null;
  if (!credential) {
    return null;
  }

  const response = credential.response as AuthenticatorAssertionResponse;
  return {
    id: credential.id,
    rawId: arrayBufferToBase64url(credential.rawId),
    type: credential.type,
    response: {
      clientDataJSON: arrayBufferToBase64url(response.clientDataJSON),
      authenticatorData: arrayBufferToBase64url(response.authenticatorData),
      signature: arrayBufferToBase64url(response.signature),
      userHandle: response.userHandle
        ? arrayBufferToBase64url(response.userHandle)
        : null,
    },
  };
}
