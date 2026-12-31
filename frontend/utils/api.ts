export const DEFAULT_API_BASE = "http://localhost:8000";

export const API_BASE = (
  process.env.NEXT_PUBLIC_QFZZ_API_BASE || DEFAULT_API_BASE
).replace(/\/$/, "");

export const TRUSTED_REQUEST_DOMAINS = [
  "archive.org",
  "freemusicarchive.org",
  "musopen.org",
  "librivox.org",
] as const;

export function isTrustedRequestUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return false;
    }
    const host = parsed.hostname.toLowerCase();
    return TRUSTED_REQUEST_DOMAINS.some(
      (domain) => host === domain || host.endsWith(`.${domain}`),
    );
  } catch {
    return false;
  }
}
