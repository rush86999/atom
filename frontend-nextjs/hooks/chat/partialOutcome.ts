/** Only an explicit backend "partial" outcome maps to the UI marker; a
 * missing or different outcome must leave the message shape untouched. */
export const explicitPartialOutcome = (value: unknown): "partial" | undefined =>
    typeof value === "string" && value.trim().toLowerCase() === "partial"
        ? "partial"
        : undefined;
