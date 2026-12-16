/**
 * Band / direction words used by the rating screens (RAG RED/AMBER/GREEN, composite
 * STRONG/ADEQUATE/MODERATE/WEAK, macro PD direction UP/DOWN) are not workflow statuses, so they are
 * not in the statusTone vocabulary. A StatusChip that shows one passes its tone explicitly from
 * this single map (contract §5: a context-specific override needs `tone=` plus a comment).
 */
import type { Tone } from "../ui";

const BAND_TONE: Record<string, Tone> = {
  RED: "bad", AMBER: "warn", GREEN: "ok",
  STRONG: "ok", GOOD: "ok", ADEQUATE: "warn", MODERATE: "warn", SATISFACTORY: "warn", WEAK: "bad",
  UP: "bad", DOWN: "ok", FLAT: "neutral", NEUTRAL: "neutral",
};

export function bandTone(band?: string | null): Tone {
  return BAND_TONE[String(band ?? "").toUpperCase()] ?? "neutral";
}
