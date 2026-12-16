/**
 * A server-written sentence with a Java collection's toString embedded in it, made readable
 * (contract §8A). The services now write these sentences cleanly at source, but the audit trail is
 * append-only, so every row written before that fix still carries the old text:
 *   "… notification SENT via OUTBOX to [RM, COMPLIANCE]"      → "… to RM, COMPLIANCE"
 *   "… 1 part-year period(s) annualised: {H1-2025=2.0}"       → "… annualised: H1-2025: 2.0"
 *   "… staging: {STAGE_1=12, STAGE_2=3}"                      → "… staging: Stage 1: 12, Stage 2: 3"
 * Only the two serialised shapes are rewritten — a list of two or more code tokens (or a list right
 * after "to", the notification recipients) and a flat key=value map — so a deliberate single tag in
 * prose ("on FAC-1 [FUND_BASED]") and a markdown link ("[text](url)") are left exactly as written.
 */
import { humanizeKey } from "../ui";

const TOKEN = "[A-Z][A-Z0-9_]*";
/** "to [A]" / "to [A, B]" — the NotificationService recipient list. */
const TO_LIST = new RegExp(`\\bto \\[(${TOKEN}(?:,\\s*${TOKEN})*)\\](?!\\()`, "g");
/** "[A, B]" — any list of two or more code tokens. */
const CODE_LIST = new RegExp(`\\[(${TOKEN}(?:,\\s*${TOKEN})+)\\](?!\\()`, "g");
/** "{k=v, k2=v2}" — a flat Java Map toString (keys are words / codes; values hold no braces, "=" or ","). */
const JAVA_MAP = /\{([\w.-]+=[^{}=,]*(?:,\s*[\w.-]+=[^{}=,]*)*)\}/g;

const items = (inner: string) => inner.split(/\s*,\s*/).filter(Boolean);

export function readableProse(text: string | null | undefined): string {
  if (text == null) return "";
  return String(text)
    .replace(TO_LIST, (_m, inner: string) => `to ${items(inner).join(", ")}`)
    .replace(CODE_LIST, (_m, inner: string) => items(inner).join(", "))
    .replace(JAVA_MAP, (_m, inner: string) => items(inner).map((pair) => {
      const i = pair.indexOf("=");
      return `${humanizeKey(pair.slice(0, i))}: ${pair.slice(i + 1).trim() || "—"}`;
    }).join(", "));
}
