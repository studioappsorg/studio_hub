/**
 * Passkeys in the browser (F9), the same as @studioapps/ui 0.5.0's until the hub moves to that
 * kit. Turns the server's WebAuthn options (JSON, from
 * `studioapps.auth.passkeys`) into a call to the device, and its answer back into JSON to post.
 * Uses the browser's own JSON helpers where it has them, and converts by hand where it doesn't.
 */

type Json = Record<string, unknown>;

export function passkeysSupported(): boolean {
  return typeof window !== 'undefined' && 'PublicKeyCredential' in window && Boolean(navigator.credentials);
}

function toBytes(value: string): ArrayBuffer {
  const base64 = value.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (value.length % 4)) % 4);
  const raw = atob(base64);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes.buffer;
}

function toText(value: ArrayBuffer | null | undefined): string | undefined {
  if (!value) return undefined;
  let raw = '';
  new Uint8Array(value).forEach((b) => (raw += String.fromCharCode(b)));
  return btoa(raw).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function withBytes(options: Json, user: boolean): Json {
  const out: Json = { ...options, challenge: toBytes(options.challenge as string) };
  if (user && options.user) out.user = { ...(options.user as Json), id: toBytes((options.user as Json).id as string) };
  for (const key of ['excludeCredentials', 'allowCredentials'] as const) {
    if (Array.isArray(options[key]))
      out[key] = (options[key] as Json[]).map((c) => ({ ...c, id: toBytes(c.id as string) }));
  }
  return out;
}

function answer(credential: PublicKeyCredential): Json {
  const own = credential as unknown as { toJSON?: () => unknown };
  if (typeof own.toJSON === 'function') return own.toJSON() as unknown as Json;
  const r = credential.response as AuthenticatorAttestationResponse & AuthenticatorAssertionResponse;
  return {
    id: credential.id,
    rawId: toText(credential.rawId),
    type: credential.type,
    clientExtensionResults: credential.getClientExtensionResults(),
    authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
    response: {
      clientDataJSON: toText(r.clientDataJSON),
      attestationObject: toText(r.attestationObject),
      authenticatorData: toText(r.authenticatorData),
      signature: toText(r.signature),
      userHandle: toText(r.userHandle),
      transports: typeof r.getTransports === 'function' ? r.getTransports() : undefined,
    },
  };
}

/** Make a new passkey from the server's registration options; returns the answer to post back. */
export async function createPasskey(optionsJson: string | Json): Promise<Json> {
  const options = typeof optionsJson === 'string' ? (JSON.parse(optionsJson) as Json) : optionsJson;
  const made = await navigator.credentials.create({ publicKey: withBytes(options, true) as unknown as PublicKeyCredentialCreationOptions });
  if (!made) throw new Error('No passkey was made');
  return answer(made as PublicKeyCredential);
}

/** Sign in with a passkey from the server's authentication options; returns the answer to post back. */
export async function usePasskey(optionsJson: string | Json): Promise<Json> {
  const options = typeof optionsJson === 'string' ? (JSON.parse(optionsJson) as Json) : optionsJson;
  const got = await navigator.credentials.get({ publicKey: withBytes(options, false) as unknown as PublicKeyCredentialRequestOptions });
  if (!got) throw new Error('No passkey was chosen');
  return answer(got as PublicKeyCredential);
}
