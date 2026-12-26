// Week U5 (lane d): how a cited answer's passages were ranked. The provenance comes from the answer's own `hybrid`
// block, never a literal flag: with no block (embedding provider none), or with any status but APPLIED, the passages
// shown ARE BM25's, so the screen keeps its own deterministic retrieval badge and columns unchanged.
import { term } from "../nomenclature";
import { Col, DeterministicBadge, Notice } from "../ui";

type Hybrid = {
  status?: string;
  reason?: string;
  methodLabel?: string | null;
  dense?: { minSimilarity?: number } | null;
  denseOnly?: number;
  embedder?: { kind?: string; label?: string } | null;
} | null | undefined;

export function hybridApplied(hybrid: Hybrid): boolean {
  return !!hybrid && hybrid.status === "APPLIED";
}

/** The retrieval badge: the screen's own label unless the answer says its passages were fused with an embedding. */
export function RetrievalBadge({ hybrid, fallbackLabel }: { hybrid: Hybrid; fallbackLabel: string }) {
  // Only the answer's own embedder kind decides the badge. DETERMINISTIC is the bundled concept embedding (no model),
  // the only kind built this release; any other kind keeps the screen's own label rather than claim a provenance.
  if (!hybridApplied(hybrid) || hybrid?.embedder?.kind !== "DETERMINISTIC") return <DeterministicBadge label={fallbackLabel} />;
  return <DeterministicBadge label="RETRIEVAL · BM25 + CONCEPT EMBEDDING" />;
}

/** A "Found by" column, added to a passage table only when the answer's ranking was APPLIED. */
export function foundByColumn<T extends { hybrid?: any }>(): Col<T> {
  return {
    key: "foundBy", header: "Found by",
    render: (p) => {
      const h = p.hybrid;
      if (!h) return <span className="muted">—</span>;
      const by = h.retrievedBy === "BOTH" ? "Both" : h.retrievedBy === "DENSE" ? "Embedding" : "BM25";
      return <span className="stack"><span>{term(by)}</span>
        {h.similarity != null && <span className="muted small">{term("similarity")} {Number(h.similarity).toFixed(4)}</span>}</span>;
    },
    value: (p) => p.hybrid ? String(p.hybrid.retrievedBy) : "",
  };
}

/** The passage columns, with "Found by" inserted after the first column only under APPLIED. */
export function withFoundBy<T extends { hybrid?: any }>(cols: Col<T>[], hybrid: Hybrid): Col<T>[] {
  if (!hybridApplied(hybrid)) return cols;
  return [...cols.slice(0, 1), foundByColumn<T>(), ...cols.slice(1)];
}

/** One plain sentence saying how the passages were ranked; nothing when the answer carries no hybrid block. */
export function HybridNote({ hybrid }: { hybrid: Hybrid }) {
  if (!hybrid || !hybrid.status) return null;
  const reason = String(hybrid.reason || "");
  const why = reason.includes(":") ? reason.slice(reason.indexOf(":") + 1).trim() : reason;
  if (hybrid.status === "APPLIED") {
    return <Notice kind="info">{term("Passages were ranked by BM25 fused with a local embedding")}: {hybrid.methodLabel}.
      {" "}{term("Embedding-only passages")}: {hybrid.denseOnly ?? 0}.</Notice>;
  }
  if (hybrid.status === "SHADOW") {
    return <Notice kind="info">{term("The passages shown are BM25's; a fused ranking was recorded beside them for review and not used")}.</Notice>;
  }
  return <Notice kind="info">{term("The passages were ranked by BM25 only")}: {why}</Notice>;
}
