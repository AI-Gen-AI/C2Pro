/**
 * Test Suite ID: S3-03
 * Roadmap Reference: S3-03 Dynamic watermark (pseudonymized ID)
 */
import { describe, expect, it } from "vitest";
import { sanitizeWatermarkPayload } from "@/components/features/evidence/watermark-sanitize";

describe("S3-03 RED - watermark sanitizer", () => {
  it("[S3-03-RED-UNIT-03] removes raw PII keys and returns only safe display fields", () => {
    const output = sanitizeWatermarkPayload({
      pseudonymId: "USR-2FD9A1",
      email: "jane.doe@acme.com",
      fullName: "Jane Doe",
      phone: "+1 (555) 010-9911",
      rawUserId: "user_123e4567-e89b-12d3-a456-426614174000",
      tenantLegalName: "Acme Construction LLC",
      environment: "staging",
    });

    expect(output).toEqual({
      pseudonymId: "USR-2FD9A1",
      environment: "staging",
    });
  });

  it("[S3-03-RED-UNIT-04] strips PII-like fragments from string values", () => {
    const output = sanitizeWatermarkPayload({
      pseudonymId: "USR-2FD9A1",
      note: "owner jane.doe@acme.com +1 555-222-8899",
      environment: "prod",
    });

    expect(output.note).not.toMatch(/@/);
    expect(output.note).not.toMatch(/\+1\s?555|555-222-8899/);
  });
});

describe("watermark sanitizer - ISO timestamps vs phone numbers", () => {
  it.each([
    "2026-12-03",
    "2026-12-03T23:29:46.450Z",
    "2026-12-03T23:29:46Z",
    "2026-12-03T23:29:46.450+01:00",
    "2026-12-03T23:29:46-0500",
  ])("keeps ISO date/datetime %s intact", (iso) => {
    expect(
      sanitizeWatermarkPayload({ pseudonymId: "USR-1", timestampIso: iso })
        .timestampIso,
    ).toBe(iso);
  });

  it.each(["+34 612 345 678", "(555) 123-4567", "+1-202-555-0143"])(
    "still redacts real phone number %s",
    (phone) => {
      const out = sanitizeWatermarkPayload({ note: `call ${phone} now` });
      expect(out.note).toBe("call [redacted-phone] now");
    },
  );

  it("redacts a phone next to an ISO timestamp without touching the timestamp", () => {
    const out = sanitizeWatermarkPayload({
      note: "+34 612 345 678 at 2026-12-03T23:29:46.450Z",
    });
    expect(out.note).toBe("[redacted-phone] at 2026-12-03T23:29:46.450Z");
  });
});

describe("watermark sanitizer - dates inside email addresses", () => {
  it.each([
    "2026-12-03@example.com",
    "person+2026-12-03@example.com",
    "person@2026-12-03.example.com",
  ])(
    "redacts %s in every display field while preserving standalone dates",
    (email) => {
      const output = sanitizeWatermarkPayload({
        pseudonymId: email,
        timestampIso: email,
        environment: email,
        note: `Contact ${email} on 2026-12-03T23:29:46.450Z at +34 612 345 678`,
      });

      expect(output).toEqual({
        pseudonymId: "[redacted-email]",
        timestampIso: "[redacted-email]",
        environment: "[redacted-email]",
        note: "Contact [redacted-email] on 2026-12-03T23:29:46.450Z at [redacted-phone]",
      });
    },
  );
});
