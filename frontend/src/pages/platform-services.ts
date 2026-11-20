/**
 * The platform services, in ONE order, for the screens that read a per-service endpoint every
 * service carries (helix-common): the Audit Trail (/api/audit, /api/audit/subject) and the
 * Notifications outbox (/api/notifications). Keeping the order here means the two screens' service
 * tabs cannot drift apart.
 */

/** Every service that includes helix-common, so every one exposes /api/audit (gateway prefixes). */
export const AUDIT_SERVICES = [
  "config", "counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limits", "workflow",
] as const;

/** The services whose notification outbox is read on the Notifications screen (copilot sends none). */
export const NOTIFICATION_SERVICES = AUDIT_SERVICES.filter((s) => s !== "copilot");

/**
 * Audit and notifications store the PascalCase entity name (Application, CadCase, …) and
 * /api/audit/subject matches it exactly. A deep link written in the UPPER_SNAKE alias form
 * (APPLICATION, CAD_CASE) is converted, so it opens the trail instead of an empty one.
 */
export function storedSubjectType(type: string): string {
  const t = type.trim();
  if (!/^[A-Z0-9_]+$/.test(t) || !/[A-Z]/.test(t)) return t;
  return t.toLowerCase().split("_").filter(Boolean).map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join("");
}
