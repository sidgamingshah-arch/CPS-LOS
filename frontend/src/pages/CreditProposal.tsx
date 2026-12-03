/**
 * Credit Proposal — the CAM authoring & compare workspace (complements the inline card on the
 * Deal Workspace). For the active deal: see where its narrative stands (drafted and reviewed on
 * Proposal Commentary, the one AI CAM host — contract §4.1), choose a CAM format and generate the
 * formal proposal (persisting, versioned), download it, view any earlier version, and compare two
 * formats SIDE-BY-SIDE via a NON-persisting preview so comparing never spams versions.
 *
 * Governance: every narrative is advisory until a named human confirms it; each proposal and
 * preview states whether a model drafted any of it from its own `llmDrafted`. The FIGURES (grade /
 * PD / pricing / DSCR) are deterministic and byte-identical across every format — a CAM format is a
 * RENDERING, not a figure source.
 *
 * Sign-off (owner decision D-L2 (d)): a named person — never the one who generated it — signs off the LATEST version
 * as the credit proposal of record. It records who and when on that version and changes nothing in the document; a
 * re-generate writes a new, unsigned version. The workflow's CREDIT_PROPOSAL stage closes on this act.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { aicam, decision, printing, peers, fmt } from "../api";
import { useApp } from "../app-context";
import { sodReason } from "../authz";
import { ChargePostureChip } from "../governed";
import {
  Badge, Button, Card, DataTable, DegradedNotice, DeterministicBadge, DocumentFrame, EmptyState, ErrorState, Field, Fold,
  GateButton, GovFlow, HumanBadge, KeyValue, LoadingState, ModuleStatus, NavLink, Notice, PageHeader, Panel, ProvenanceBadge,
  RefusalNotice, RequireDeal,
  Select, StatusChip,
  Unchanged, printDocumentFrame, useAction, useAsync, type Col,
} from "../ui";
import { ProposalCitations } from "./proposal-citations";
import { PeerBenchmark } from "../PeerBenchmark";

// The segment-specific section builders — rendered from already-computed figures only (no new math).
const SEGMENT_SECTION_KEYS = new Set(["dscr_waterfall", "rent_roll", "scf_program"]);
const STANDARD = { code: "STANDARD", label: "Standard universal CAM" };

type Section = { key: string; title: string };
type FormatView = { code: string; label: string; segment?: string; sections: Section[]; recommended?: boolean };
type Preview = {
  applicationReference: string; format: string; label: string; sections: string[];
  markdown: string; html: string; citations: Record<string, any>; llmDrafted: boolean;
};
type CompareRow = { key: string; title: string; inA: boolean; inB: boolean; seg: boolean };

/**
 * Sign off the credit proposal of record — its latest version (D-L2 (d)). The signer is never the person who generated
 * that version (maker ≠ checker, server-enforced; the gate shows the reason before the click). Signing records who and
 * when on the version; the document is unchanged, and a re-generate writes a new version that is signed afresh.
 */
function ProposalSignOff({ reference, doc, reload }: { reference: string; doc: any; reload: () => void }) {
  const { actor } = useApp();
  const act = useAction();
  if (doc.signedOffBy) {
    return (
      <div className="row" data-signoff="signed">
        <HumanBadge label="SIGNED OFF" />
        <StatusChip status="SIGNED" label="SIGNED OFF" />
        <span className="small">
          v{doc.version} signed off by <span className="ref">{doc.signedOffBy}</span>
          {doc.signedOffAt ? <> on {fmt.dateTime(doc.signedOffAt)}</> : null}. A re-generate writes a new version, which is signed off afresh.
        </span>
      </div>
    );
  }
  const reason = sodReason(actor, { maker: doc.generatedBy, rule: "GENERATOR ≠ SIGNER", makerRole: "generator" });
  return (
    <div className="stack" data-signoff="open">
      <div className="row gap-6">
        <StatusChip status="AWAITING" label="AWAITING SIGN-OFF" />
        <span className="muted small">A named person other than its generator signs off v{doc.version} as the proposal of record.</span>
      </div>
      <div className="row">
        <GateButton allowed={!reason} reason={reason} busy={act.busy}
          consequence={<>your sign-off of credit proposal v{doc.version} as the proposal of record, in your name. The document does not change; a re-generate writes a new version that is signed off afresh</>}
          nextOwner="the deal is routed for its credit decision at the DoA authority"
          onClick={() => act.run(() => decision.signOffProposal(reference, doc.version, actor), {
            confirm: {
              title: `Sign off credit proposal v${doc.version}?`,
              body: <>Generated {fmt.dateTime(doc.generatedAt)} by <b>{doc.generatedBy || "—"}</b>{doc.format ? ` under the ${doc.format} format` : ""}. Read the version below before signing it off.</>,
              confirmLabel: "Sign off",
            },
            success: `Credit proposal v${doc.version} signed off`,
            reload,
          })}>Sign off proposal</GateButton>
      </div>
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined} />}
    </div>
  );
}

/**
 * Where the deal's proposal narrative stands. Proposal Commentary is the one host of AI CAM and the
 * built-in drafter (contract §4.1); this card only counts the entries by their review state and links
 * there. Only confirmed narrative is woven into a generated proposal.
 */
function NarrativeSummaryCard({ reference }: { reference: string }) {
  const status = useAsync(() => aicam.status(), []);
  const rows = useAsync<any[]>(() => aicam.narratives(reference), [reference]);
  const list = rows.data ?? [];
  const count = (st: string) => list.filter((r) => r.status === st).length;
  const aiCam = list.filter((r) => r.source === "AICAM").length;
  return (
    <Card title="Proposal narrative"
      sub="AI CAM narrative and the built-in drafter (offline fallback) are drafted and reviewed on Proposal Commentary. Only confirmed narrative is woven into a generated proposal."
      right={<ModuleStatus module="AI CAM" status={status.data ? { available: status.data.available, message: status.data.message } : null} />}>
      <div className="stack">
        {rows.loading && !rows.data ? <LoadingState label="Loading the proposal narrative" />
          : rows.error ? <DegradedNotice source="Proposal commentary" error={rows.error}>the narrative counts are not shown</DegradedNotice>
          : list.length === 0 ? <EmptyState glyph="§" title="No narrative drafted yet" sub="Draft it with AI CAM, or the built-in drafter (offline fallback), on Proposal Commentary." />
          : (
            <KeyValue items={[
              ["Confirmed", <span className="num">{count("CONFIRMED")}</span>],
              ["Awaiting review", <span className="num">{count("DRAFT")}</span>],
              ["Rejected", <span className="num">{count("REJECTED")}</span>],
              ["Held (failed a check)", <span className="num">{count("HELD")}</span>],
              ["Drafted by AI CAM", <span className="num">{aiCam} of {list.length}</span>],
            ]} />
          )}
        <div className="row">
          <NavLink to="commentary" kind="button">Draft and review on Proposal Commentary →</NavLink>
        </div>
      </div>
    </Card>
  );
}

export default function CreditProposal() {
  return (
    <div className="grid">
      <PageHeader context="deal" lanes={["ai", "human", "det"]} aiCapability="commentary"
        actions={<>
          <NavLink to="commentary" kind="chip">Proposal Commentary →</NavLink>
          <NavLink to="cockpit" kind="chip">Decision Cockpit →</NavLink>
        </>} />
      <RequireDeal title="Pick a deal to author its credit proposal"
        sub="Choose a deal in the Deal picker above. The proposal is grounded in the deal's data; figures are deterministic and identical across CAM formats.">
        {(ref, deal) => <ProposalBody key={ref} reference={ref} deal={deal} />}
      </RequireDeal>
    </div>
  );
}

function ProposalBody({ reference, deal }: { reference: string; deal: any }) {
  const { actor, notify } = useApp();
  const segment: string | undefined = deal?.segment;
  const sector: string | undefined = deal?.sector;

  const formats = useAsync<FormatView[]>(() => decision.proposalFormats(segment), [segment]);
  const fmtList = formats.data || [];
  const formatOptions = fmtList.length === 0
    ? [STANDARD]
    : fmtList.map((f) => ({ code: f.code, label: `${f.label || f.code}${f.recommended ? " · default" : ""}` }));
  const segDefault = useMemo(() => fmtList.find((f) => f.recommended)?.code || "STANDARD", [fmtList]);

  // Persisting-generate side. 404 = none generated yet.
  const latest = useAsync<any>(() => decision.latestProposal(reference), [reference]);
  const versions = useAsync<any[]>(() => decision.proposalVersions(reference), [reference]);
  const latestDoc = latest.errorStatus === 404 ? null : latest.data;
  const [genFormat, setGenFormat] = useState<string>("");
  const chosenFormat = genFormat || segDefault;
  const gen = useAction();
  const latestFrame = useRef<HTMLIFrameElement>(null);
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const viewed = (versions.data || []).find((v) => v.version === viewVersion) ?? null;

  const downloadPdf = () => printing.print(printing.proposalHtml(reference, actor), notify);
  // Word (.rtf) / Excel (SpreadsheetML) office output — every figure quoted verbatim from the
  // proposal of record; served as an attachment, the proposal stays byte-identical.
  const downloadRtf = () => printing.downloadProposal(reference, "rtf", actor, notify);
  const downloadExcel = () => printing.downloadProposal(reference, "xlsx", actor, notify);

  // Compare side
  const [fmtA, setFmtA] = useState<string>("");
  const [fmtB, setFmtB] = useState<string>("");
  useEffect(() => {
    // Seed A = segment default, B = the first format that isn't A.
    if (fmtList.length === 0) return;
    setFmtA((prev) => prev || segDefault);
    setFmtB((prev) => prev || (fmtList.find((f) => f.code !== segDefault)?.code ?? "STANDARD"));
  }, [fmtList, segDefault]);
  const defA = fmtList.find((f) => f.code === fmtA);
  const defB = fmtList.find((f) => f.code === fmtB);

  // Ordered union of section keys across A then B (preserve A's order, append B-only).
  const compareRows = useMemo(() => {
    const rows: CompareRow[] = [];
    const seen = new Set<string>();
    const push = (s: Section) => {
      if (seen.has(s.key)) return;
      seen.add(s.key);
      rows.push({
        key: s.key, title: s.title,
        inA: !!defA?.sections.some((x) => x.key === s.key),
        inB: !!defB?.sections.some((x) => x.key === s.key),
        seg: SEGMENT_SECTION_KEYS.has(s.key),
      });
    };
    (defA?.sections || []).forEach(push);
    (defB?.sections || []).forEach(push);
    return rows;
  }, [defA, defB]);

  const [previews, setPreviews] = useState<[Preview, Preview] | null>(null);
  const cmp = useAction();
  // Clear stale previews when the chosen formats change.
  useEffect(() => { setPreviews(null); }, [fmtA, fmtB]);

  const compareCols: Col<CompareRow>[] = [
    { key: "title", header: "Section", render: (r) => <span>{r.title}{r.seg && <> <Badge kind="info">segment-specific</Badge></>}</span> },
    { key: "inA", header: defA?.label || fmtA || "A", align: "center", render: (r) => (r.inA ? <span className="cmp-yes">✓</span> : <span className="cmp-no">—</span>) },
    { key: "inB", header: defB?.label || fmtB || "B", align: "center", render: (r) => (r.inB ? <span className="cmp-yes">✓</span> : <span className="cmp-no">—</span>) },
    { key: "differs", header: "", sortable: false, render: (r) => (r.inA !== r.inB ? <StatusChip status="DIFFERS" /> : null) },
  ];

  const peersKey = `${reference}:${segment ?? ""}:${sector ?? ""}`;
  const loadPeers = async () => {
    try {
      return await peers.forDeal(reference);
    } catch {
      // A pre-booking deal has no booked subject metrics: fall back to its segment / sector cohort.
      return await peers.adhoc({ segment: segment as string, sector, excludeRef: reference });
    }
  };

  return (
    <>
      {/* ── generate (persisting) — the act this screen exists for, so it leads ── */}
      <Card title="Generate proposal · persisting"
        sub="Assembles a NEW, versioned proposal under the chosen CAM format and records it. Compare below uses a non-persisting preview instead."
        right={latestDoc ? <ProvenanceBadge modelDrafted={latestDoc.llmDrafted} aiLabel="AI-DRAFTED NARRATIVE" engineLabel="DETERMINISTICALLY ASSEMBLED" /> : undefined}>
        <div className="stack">
          <Notice kind="info">
            A CAM format reshapes only the section <b>layout</b>: the grade, PD, pricing and DSCR are quoted verbatim from the
            engines. <DeterministicBadge label="FIGURES · IDENTICAL ACROSS FORMATS" />
          </Notice>
          {formats.error && <DegradedNotice source="Format catalogue" error={formats.error}>only the standard format is offered</DegradedNotice>}
          <div className="form-grid">
            <Field label="CAM format">
              <Select value={chosenFormat} onChange={setGenFormat} options={formatOptions} ariaLabel="CAM format" />
            </Field>
            <div className="row mt-16">
              {segment && <Badge kind="info">segment · {segment}</Badge>}
              <Badge kind="info">default format · {segDefault}</Badge>
            </div>
          </div>
          <div className="row">
            <Button busy={gen.busy} onClick={() => gen.run(() => decision.generateProposal(reference, actor, chosenFormat), {
              success: `Credit proposal generated (${chosenFormat}) — a named human reviews and signs it`,
              reload: () => { latest.reload(); versions.reload(); },
            })}>{latestDoc ? "Re-generate" : "Generate proposal"}</Button>
            <ChargePostureChip reference={reference} />
          </div>
          {latest.loading && !latest.data ? <LoadingState label="Loading the latest proposal" />
            : latest.error && latest.errorStatus !== 404 ? <ErrorState what="the latest proposal" error={latest.error} status={latest.errorStatus} onRetry={latest.reload} />
            : !latestDoc ? <EmptyState glyph="§" title="No proposal generated yet" sub="Pick a format and generate." />
            : (
              <div className="stack">
                <GovFlow modelDrafted={!!latestDoc.llmDrafted} aiLabel="AI DRAFTED NARRATIVE" engineLabel="DETERMINISTICALLY ASSEMBLED"
                  ai="NARRATIVE" human="HUMAN CONFIRMS" note="figures are deterministic" />
                <div className="row">
                  <Badge kind="info">v{latestDoc.version}</Badge>
                  {latestDoc.format && <Badge kind="info">CAM · {latestDoc.format}</Badge>}
                  <span className="muted small">Generated {fmt.dateTime(latestDoc.generatedAt)} by {latestDoc.generatedBy}</span>
                </div>
                <ProposalSignOff reference={reference} doc={latestDoc} reload={() => { latest.reload(); versions.reload(); }} />
                <div className="row">
                  <Button kind="ghost" onClick={downloadPdf}>Download PDF</Button>
                  <Button kind="ghost" onClick={downloadRtf}>Word (.rtf)</Button>
                  <Button kind="ghost" onClick={downloadExcel}>Excel</Button>
                  <Button kind="ghost" onClick={() => printDocumentFrame(latestFrame.current)}>Print</Button>
                </div>
                <DocumentFrame ref={latestFrame} html={latestDoc.html} title={`Credit proposal v${latestDoc.version}`} maxHeight={460} />
                <Fold label="Show the citations (every figure traces to a platform service)">
                  <ProposalCitations citations={latestDoc.citations || {}} />
                </Fold>
              </div>
            )}
          {gen.refusal && <RefusalNotice message={gen.refusal} kind={gen.refusalKind ?? undefined} />}
        </div>
      </Card>

      {/* ── the narrative: a compact summary; AI CAM and the built-in drafter live on Proposal Commentary ── */}
      <NarrativeSummaryCard reference={reference} />

      {/* ── version history (a failed read stays visible; the list itself is history, behind a fold) ── */}
      <Card title="Version history"
        right={<NavLink to="doccompare" kind="chip">Document Compare →</NavLink>}>
        {versions.error && versions.errorStatus !== 404
          ? <ErrorState what="proposal versions" error={versions.error} status={versions.errorStatus} onRetry={versions.reload} />
          : (
            <Fold label="Show the proposal versions"
              count={versions.errorStatus === 404 ? 0 : versions.data ? versions.data.length : null}>
              <span className="muted small">
                Every generate creates a new version so the trail is intact. Comparing formats below never adds a version.
              </span>
              <DataTable id="proposal-versions" loading={versions.loading && !versions.data}
                rows={versions.errorStatus === 404 ? [] : (versions.data || [])} rowKey={(v: any) => String(v.id)}
                initialSort={{ key: "version", dir: "desc" }}
                onRowClick={(v: any) => setViewVersion((x) => (x === v.version ? null : v.version))}
                rowClassName={(v: any) => (v.version === viewVersion ? "is-selected" : undefined)}
                empty={<EmptyState glyph="§" title="No versions yet" sub="Generate the proposal above." />}
                columns={[
                  { key: "version", header: "Version", nowrap: true, render: (v: any) => <span className="ref">v{v.version}</span> },
                  { key: "format", header: "Format", render: (v: any) => (v.format ? <Badge kind="info">{v.format}</Badge> : "—") },
                  { key: "llmDrafted", header: "Narrative", sortable: false, render: (v: any) => (
                    <ProvenanceBadge modelDrafted={v.llmDrafted} aiLabel="AI-DRAFTED" engineLabel="DETERMINISTIC" />
                  ) },
                  { key: "sections", header: "Sections", align: "right", value: (v: any) => (v.sections || []).length, render: (v: any) => (v.sections || []).length },
                  { key: "generatedAt", header: "Generated", nowrap: true, value: (v: any) => v.generatedAt ?? "", render: (v: any) => fmt.dateTime(v.generatedAt) },
                  { key: "generatedBy", header: "By", render: (v: any) => <span className="ref">{v.generatedBy || "—"}</span> },
                  { key: "signedOffBy", header: "Signed off by", value: (v: any) => v.signedOffBy ?? "",
                    render: (v: any) => (v.signedOffBy ? <span className="ref">{v.signedOffBy}</span> : <span className="muted">—</span>) },
                ]} />
              {viewed && (
                <Panel title={<>Version <span className="ref">v{viewed.version}</span>{viewed.format ? ` · ${viewed.format}` : ""}</>}
                  right={<Button kind="ghost" size="sm" onClick={() => setViewVersion(null)}>Close</Button>}>
                  <DocumentFrame html={viewed.html} title={`Credit proposal v${viewed.version}`} maxHeight={460} />
                </Panel>
              )}
            </Fold>
          )}
      </Card>

      {/* ── side-by-side format compare ── */}
      <Card title="Compare formats · side-by-side"
        right={<DeterministicBadge label="COMPARE · NO PERSIST" />}>
        <Fold label="Show the format comparison">
          <span className="muted small">
            Choose two CAM formats to see how their section layouts differ, and optionally render both bodies through a
            NON-persisting preview.
          </span>
          <div className="form-grid">
            <Field label="Format A"><Select value={fmtA} onChange={setFmtA} options={formatOptions} /></Field>
            <Field label="Format B"><Select value={fmtB} onChange={setFmtB} options={formatOptions} /></Field>
          </div>
          <DataTable minimal={compareRows.length <= 12} id="proposal-format-compare" rows={compareRows} rowKey={(r) => r.key}
            rowClassName={(r) => (r.inA !== r.inB ? "cmp-differs" : undefined)} columns={compareCols}
            empty="Pick two formats to compare their sections." />
          <div className="row">
            <Button busy={cmp.busy} disabled={!fmtA || !fmtB || fmtA === fmtB}
              onClick={() => cmp.run(() => Promise.all([decision.previewProposal(reference, fmtA), decision.previewProposal(reference, fmtB)]), {
                onDone: (r) => setPreviews(r as [Preview, Preview]),
              })}>Render both (no version)</Button>
            {fmtA === fmtB && <span className="muted small">Pick two different formats to render a comparison.</span>}
          </div>
          {previews && (
            <>
              <span className="muted small">
                Rendered from a non-persisting preview — no proposal version was created. The figures are identical in both;
                only the section layout changes. <Unchanged label="PRESERVED" />
              </span>
              <div className="grid cols-2">
                {previews.map((p, i) => (
                  <div key={i} className="stack">
                    <div className="row">
                      <Badge kind="info">{p.format}</Badge>
                      <ProvenanceBadge modelDrafted={p.llmDrafted} aiLabel="AI-DRAFTED NARRATIVE" engineLabel="DETERMINISTICALLY ASSEMBLED" />
                      <span className="muted small">{p.sections.length} sections</span>
                    </div>
                    <DocumentFrame html={p.html} title={`Preview · ${p.format}`} maxHeight={520} />
                  </div>
                ))}
              </div>
            </>
          )}
        </Fold>
      </Card>

      {/* ── peer comparison (cross-cutting peer-cohort benchmark; carries its own lane chip) ── */}
      <Card title="Peer comparison">
        <Fold label="Show where this deal sits among comparable booked exposures">
          <span className="muted small">
            PD · LGD · RWA density · EAD · RAROC · priced rate. Context for the memo, never a figure of record.
          </span>
          {segment ? <PeerBenchmark key={peersKey} load={loadPeers} /> : (
            <EmptyState glyph="◴" title="Segment unavailable"
              sub="The peer cohort is keyed on the deal's segment. Once the deal carries a segment, the benchmark appears here." />
          )}
        </Fold>
      </Card>
    </>
  );
}
