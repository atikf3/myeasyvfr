/**
 * Only plain web links may reach an href: https: always, http: too (some
 * aerodrome webcam pages are http-only). Anything else (javascript:, data:,
 * vbscript:, relative or malformed) returns null and must not be rendered
 * as a link.
 */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url.trim());
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
  } catch {
    return null;
  }
}
