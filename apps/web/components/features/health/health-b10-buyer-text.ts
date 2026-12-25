const internalId = /\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b/i;

/** Source text is not a buyer-facing reference when it contains an internal ID. */
export function buyerText(
  value: string | null | undefined,
): string | undefined {
  const label = value?.trim();
  return label && !internalId.test(label) ? label : undefined;
}
