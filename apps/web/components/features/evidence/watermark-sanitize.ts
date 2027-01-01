/**
 * Test Suite ID: S3-03
 * Roadmap Reference: S3-03 Dynamic watermark (pseudonymized ID)
 */

export interface WatermarkPayloadInput {
  pseudonymId?: unknown;
  timestampIso?: unknown;
  environment?: unknown;
  note?: unknown;
  [key: string]: unknown;
}

export interface SafeWatermarkPayload {
  pseudonymId?: string;
  timestampIso?: string;
  environment?: string;
  note?: string;
  [key: string]: string | undefined;
}

// ISO-8601 date or datetime (YYYY-MM-DD, optional THH:MM[:SS[.fff]] and Z/offset).
// Protected from the phone scrub: "2026-12-03T23:29:46.450Z" is not a phone number.
const ISO_DATE_RE =
  /\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d{1,9})?)?(?:Z|[+-]\d{2}(?::?\d{2})?)?)?(?!\d)/g;
// Private-use sentinel (not a digit/space/paren, so the phone scrub cannot span it).
const ISO_MARK = "\uE000";
const ISO_PLACEHOLDER_RE = new RegExp(`${ISO_MARK}(\\d+)${ISO_MARK}`, "g");
const PHONE_RE = /\+?\(?\d[\d()\-\s]{7,}\d/g;

function scrubPotentialPii(value: string): string {
  // Scrub emails before temporarily protecting dates: an email local part or
  // domain may itself contain an ISO-looking date.
  const withoutEmails = value.replace(
    /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi,
    "[redacted-email]",
  );
  const isoDates: string[] = [];
  const withoutDates = withoutEmails.replace(ISO_DATE_RE, (match) => {
    isoDates.push(match);
    return `${ISO_MARK}${isoDates.length - 1}${ISO_MARK}`;
  });
  return withoutDates
    .replace(PHONE_RE, "[redacted-phone]")
    .replace(
      ISO_PLACEHOLDER_RE,
      (_m, index: string) => isoDates[Number(index)] ?? "",
    )
    .replace(/\s+/g, " ")
    .trim();
}

function sanitizeString(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const normalized = scrubPotentialPii(value);
  return normalized.length > 0 ? normalized : undefined;
}

export function sanitizeWatermarkPayload(
  input: WatermarkPayloadInput,
): SafeWatermarkPayload {
  const safe: SafeWatermarkPayload = {};

  const pseudonymId = sanitizeString(input.pseudonymId);
  const timestampIso = sanitizeString(input.timestampIso);
  const environment = sanitizeString(input.environment);
  const note = sanitizeString(input.note);

  if (pseudonymId) safe.pseudonymId = pseudonymId;
  if (timestampIso) safe.timestampIso = timestampIso;
  if (environment) safe.environment = environment;
  if (note) safe.note = note;

  return safe;
}
