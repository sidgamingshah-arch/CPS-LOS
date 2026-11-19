import { useEffect, useRef, useState } from "react";
import { finExtract, fmt } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, Field, GovFlow, HumanBadge, Select, useAsync } from "../ui";

/**
 * FinExtract — the financial-statement extractor, built into CPS as a module.
 *
 * The flow on this panel is the governance, not a decoration of it:
 *   1. SEND: the analyst sends the statement; origination forwards it to the module server-side.
 *   2. SNAPSHOT (advisory): CPS freezes the module's figures, mapped onto the spread's lines, each
 *      with its page and position. Nothing has reached the spread.
 *   3. ADOPT: a named human accepts the snapshot as ONE batch, on the basis they pick for this deal.
 *      That drafts an UNCONFIRMED spread whose maker is the adopter.
 *   4. CONFIRM (below, on the grid): a DIFFERENT human confirms the spread; the adopter is refused.
 */
export default function FinExtractPanel({ refId, onAdopted }: { refId: string; onAdopted: () => void }) {
  const { actor, notify } = useApp();
  const status = useAsync(() => finExtract.status().catch(() => null), []);
  const runs = useAsync(() => finExtract.list(refId).catch(() => []), [refId]);
  const [selected, setSelected] = useState<number | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [basis, setBasis] = useState("STANDALONE");
  const [note, setNote] = useState("");
  const [adoptResult, setAdoptResult] = useState<any>(null);
  const [source, setSource] = useState<{ page: number; bbox?: any; label?: string; url?: string } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const list: any[] = runs.data || [];
  const run = list.find((r) => r.id === selected) || list[0] || null;
  const available = status.data?.available ?? false;

  // A RUNNING run is polled until the module finishes; the GET itself snapshots it.
  useEffect(() => {
    if (!run || run.status !== "RUNNING") return;
    const t = setTimeout(async () => {
      try { await finExtract.get(refId, run.id, actor); } catch { /* shown on next load */ }
      runs.reload();
    }, 2000);
    return () => clearTimeout(t);
  }, [run?.id, run?.status, refId]);

  useEffect(() => () => { if (source?.url) URL.revokeObjectURL(source.url); }, [source?.url]);

  const send = async () => {
    if (!file) return;
    setBusy(true);
    try {
      const r = await finExtract.start(refId, file, actor);
      setSelected(r.id); setAdoptResult(null);
      notify(r.status === "READY" ? "FinExtract snapshot ready — review it, then adopt or reject" : "Sent to FinExtract");
      setFile(null); if (fileInput.current) fileInput.current.value = "";
      runs.reload();
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };

  const adopt = async () => {
    if (!run) return;
    setBusy(true);
    try {
      const r = await finExtract.adopt(refId, run.id, { basis, note: note || undefined }, actor);
      setAdoptResult(r);
      notify(`Adopted as one batch of ${r.run.adoptedFigureCount} figures — a different person now confirms the spread`);
      runs.reload(); onAdopted();
    } catch (e: any) { notify(e.message, true); } finally { setBusy(false); }
  };

  const reject = async () => {
    if (!run) return;
    const reason = window.prompt("Reason for rejecting this FinExtract run:");
    if (!reason) return;
    try { await finExtract.reject(refId, run.id, reason, actor); notify("Run rejected"); runs.reload(); }
    catch (e: any) { notify(e.message, true); }
  };

  const showSource = async (page: number, bbox?: any, label?: string) => {
    if (!run || !page) return;
    try {
      const url = await finExtract.pageImage(refId, run.id, page, actor);
      setSource({ page, bbox, label, url });
    } catch (e: any) { notify(e.message, true); }
  };

  const snap = run?.snapshot || null;
  const periods: any[] = snap?.periods || [];
  const unmapped: any[] = snap?.unmapped || [];
  const bases: string[] = (snap?.bases || []).map((b: any) => (b == null ? "NOT STATED" : String(b)));
  const batchSize = periods.reduce((n, p) => n + (p.lines || []).length, 0);
  const ccy = (p: any) => p.currency || snap?.units?.currency || "INR";

  return (
    <Card title="FinExtract · financial-statement extraction"
      sub="Send the audited statements. CPS keeps its own snapshot of what the module read, with the page and position of every figure. Nothing reaches the spread until a named person adopts the snapshot as one batch, and a different person then confirms the spread."
      right={<span className="btnrow" style={{ gap: 6 }}>
        {status.data && (available
          ? <Badge kind="ok">MODULE ONLINE</Badge>
          : <Badge kind="warn">MODULE OFFLINE · BUILT-IN FALLBACK</Badge>)}
      </span>}>
      <GovFlow modelDrafted={run && run.status !== "RUNNING" ? !!run.modelCalled : undefined} lane="deterministic"
        aiLabel="FINEXTRACT EXTRACTS · MODEL-MAPPED" engineLabel="FINEXTRACT EXTRACTS · RULE-MAPPED"
        ai="FINEXTRACT EXTRACTS" human="ANALYST ADOPTS ONE BATCH → CHECKER CONFIRMS"
        note={run ? (run.modelCalled
          ? "The module called a model to map captions on this run."
          : "The module mapped captions with its own rules on this run; no model was called.") : undefined} />

      {!available && status.data && (
        <div className="gate" style={{ marginTop: 8 }}>
          {status.data.message} Use <strong>Populate from built-in extraction (fallback)</strong> above after extracting the
          statement on Doc Intelligence. That path is labelled as the fallback on the spread version it creates.
        </div>
      )}

      <div className="grid cols-3" style={{ alignItems: "end", marginTop: 10 }}>
        <Field label="Audited financial statements (PDF)">
          <input ref={fileInput} type="file" accept=".pdf,.xlsx,.xls,.csv"
            onChange={(e) => setFile(e.target.files?.[0] || null)} />
        </Field>
        <div className="btnrow">
          <Button disabled={!file || !available} busy={busy} onClick={send}>Send to FinExtract</Button>
        </div>
        {list.length > 1 && (
          <Field label="Run">
            <Select value={String(run?.id ?? "")} onChange={(v) => { setSelected(Number(v)); setAdoptResult(null); }}
              options={list.map((r) => ({ code: String(r.id), label: `#${r.id} · ${r.fileName} · ${r.status}` }))} />
          </Field>
        )}
      </div>

      {run && (
        <div style={{ marginTop: 12 }}>
          <div className="btnrow" style={{ gap: 6, flexWrap: "wrap" }}>
            <Badge kind={run.status === "ADOPTED" ? "ok" : run.status === "READY" ? "info"
              : run.status === "FAILED" || run.status === "REJECTED" ? "bad" : ""}>{run.status}</Badge>
            <span className="muted">Run #{run.id} · {run.fileName} · module run {run.moduleRunId}</span>
            {run.moduleRulebook && <span className="muted">· chart {run.moduleRulebook}</span>}
          </div>
          <div className="gate" style={{ marginTop: 6 }}>{run.batchStatement}</div>
          {run.error && <div className="gate" style={{ marginTop: 6 }}>{run.error}</div>}
          {(snap?.warnings || []).map((w: string, i: number) => (
            <div key={i} className="gate" style={{ marginTop: 6 }}>⚠ {w}</div>
          ))}
        </div>
      )}

      {run && periods.length > 0 && (
        <div style={{ display: "grid", gridTemplateColumns: source ? "minmax(0,1.2fr) minmax(0,1fr)" : "1fr", gap: 12, marginTop: 10 }}>
          <div>
            {periods.map((p) => (
              <div key={p.periodKey} style={{ marginBottom: 10 }}>
                <div className="muted" style={{ marginBottom: 4 }}>
                  Period ending <strong>{p.periodEnd || p.periodKey}</strong> · basis <strong>{p.basis || "not stated"}</strong> · {ccy(p)}
                  {" "}· {(p.lines || []).length} figure(s)
                </div>
                <table>
                  <thead><tr><th>Spread line</th><th style={{ textAlign: "right" }}>Figure</th><th>Read from</th><th>Confidence</th></tr></thead>
                  <tbody>
                    {(p.lines || []).map((l: any) => (
                      <tr key={l.cpsKey}>
                        <td>{l.label}</td>
                        <td style={{ textAlign: "right" }} title={fmt.moneyFull(l.value, ccy(p))}>{fmt.money(l.value, ccy(p))}</td>
                        <td>
                          {(l.components || []).map((c: any, i: number) => (
                            <div key={i}>
                              <a href="#" onClick={(e) => { e.preventDefault(); showSource(c.page, c.bbox, c.sourceLabel); }}>
                                {c.sourceLabel} · p{c.page}
                              </a>
                              {l.components.length > 1 && <span className="muted"> · {fmt.money(c.value, ccy(p))}</span>}
                            </div>
                          ))}
                        </td>
                        <td>{l.confidence == null ? <span className="muted">not stated</span> : `${Math.round(l.confidence * 100)}%`}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}

            {unmapped.length > 0 && (
              <details style={{ marginTop: 6 }}>
                <summary>{unmapped.length} printed line(s) held back — not adopted</summary>
                <table>
                  <thead><tr><th>Printed line</th><th style={{ textAlign: "right" }}>Figure</th><th>Why</th></tr></thead>
                  <tbody>
                    {unmapped.map((u: any, i: number) => (
                      <tr key={i}>
                        <td>
                          {u.page ? <a href="#" onClick={(e) => { e.preventDefault(); showSource(u.page, u.bbox, u.sourceLabel); }}>
                            {u.sourceLabel} · p{u.page}</a> : u.sourceLabel}
                        </td>
                        <td style={{ textAlign: "right" }}>{u.value == null ? "—" : fmt.money(u.value, snap?.units?.currency || "INR")}</td>
                        <td><Badge>{u.reason}</Badge> <span className="muted">{u.detail}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            )}

            {(snap?.crossChecks || []).length > 0 && (
              <div className="muted" style={{ marginTop: 8 }}>
                Printed derived lines (compared with the engine after adoption, never adopted):{" "}
                {(snap.crossChecks || []).map((c: any) => `${c.sourceLabel} ${fmt.money(c.value, snap?.units?.currency || "INR")}`).join(" · ")}
              </div>
            )}
          </div>

          {source && (
            <div>
              <div className="btnrow" style={{ justifyContent: "space-between" }}>
                <span className="muted">Source · page {source.page}{source.label ? ` · ${source.label}` : ""}</span>
                <Button kind="ghost" onClick={() => setSource(null)}>Close</Button>
              </div>
              <div style={{ position: "relative", border: "1px solid var(--line)", marginTop: 4 }}>
                {source.url && <img src={source.url} alt={`Source page ${source.page}`} style={{ width: "100%", display: "block" }} />}
                {source.bbox && (
                  <div aria-hidden="true" style={{
                    position: "absolute", left: `${source.bbox.x0 * 100}%`, top: `${source.bbox.y0 * 100}%`,
                    width: `${(source.bbox.x1 - source.bbox.x0) * 100}%`, height: `${(source.bbox.y1 - source.bbox.y0) * 100}%`,
                    outline: "2px solid var(--ai)", background: "var(--ai-soft)", opacity: 0.6,
                  }} />
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {run && run.status === "READY" && (
        <div className="grid cols-3" style={{ alignItems: "end", marginTop: 12 }}>
          <Field label="Basis for this deal" hint={`The module states: ${bases.join(", ") || "none"}`}>
            <Select value={basis} onChange={setBasis}
              options={[{ code: "STANDALONE", label: "Standalone" }, { code: "CONSOLIDATED", label: "Consolidated" }]} />
          </Field>
          <Field label="Note (optional)">
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. checked to signed accounts" />
          </Field>
          <div className="btnrow">
            <HumanBadge label="YOU ADOPT · SOMEONE ELSE CONFIRMS" />
            <Button busy={busy} onClick={adopt}>Adopt as one batch of {batchSize} figures</Button>
            <Button kind="ghost" onClick={reject}>Reject run</Button>
          </div>
        </div>
      )}

      {adoptResult && (
        <div style={{ marginTop: 10 }}>
          <div className="gate">
            Spread version {adoptResult.run.spreadVersionNo} drafted from batch #{adoptResult.run.id}. It is a <strong>DRAFT</strong>:
            confirm it on the grid below as a different person (the adopter is refused).
          </div>
          {(adoptResult.crossChecks || []).length > 0 && (
            <table style={{ marginTop: 6 }}>
              <thead><tr><th>Engine line</th><th style={{ textAlign: "right" }}>Printed</th><th style={{ textAlign: "right" }}>Engine</th><th /></tr></thead>
              <tbody>
                {adoptResult.crossChecks.map((c: any) => (
                  <tr key={c.line}>
                    <td>{c.line}</td>
                    <td style={{ textAlign: "right" }}>{fmt.money(c.printed, snap?.units?.currency || "INR")}</td>
                    <td style={{ textAlign: "right" }}>{c.engine == null ? "—" : fmt.money(c.engine, snap?.units?.currency || "INR")}</td>
                    <td>{c.agree ? <Badge kind="ok">AGREES</Badge> : <Badge kind="warn">DIFFERS</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {(adoptResult.warnings || []).map((w: string, i: number) => <div key={i} className="gate" style={{ marginTop: 6 }}>⚠ {w}</div>)}
        </div>
      )}
    </Card>
  );
}
