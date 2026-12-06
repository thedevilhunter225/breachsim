const MINUTE_MS = 60_000;
const DEFAULT_TOKEN_LIFETIME_MS = 25 * MINUTE_MS;
const MAX_RENEWAL_LEAD_MS = 5 * MINUTE_MS;

export function sessionTokenTiming(expiresInSeconds: number | null | undefined, receivedAt: number) {
  const lifetime = expiresInSeconds != null && Number.isFinite(expiresInSeconds) && expiresInSeconds >= 0
    ? expiresInSeconds * 1000
    : DEFAULT_TOKEN_LIFETIME_MS;
  const lead = Math.min(MAX_RENEWAL_LEAD_MS, lifetime / 5);
  return { expiresAt: receivedAt + lifetime, renewAt: receivedAt + lifetime - lead };
}
