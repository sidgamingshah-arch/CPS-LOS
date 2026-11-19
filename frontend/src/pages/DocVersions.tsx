/**
 * DocVersions — Pre-populated document generation, DMS version history, stage↔template bindings.
 *
 * Three things a documentation desk needs and could not do before:
 *
 *  1. GENERATE PRE-POPULATED. A document arrives filled from the deal's own deterministic data —
 *     obligor identity, every facility and sublimit with its amount / tenor / pricing, collateral
 *     and its perfection state, covenants, conditions precedent, the approved DoA authority and the
 *     NAMED approver, and the authoritative rating / pricing figures. The field ledger beside the
 *     preview shows each substituted value with the system of record that owns it, so the document
 *     reconciles field-by-field rather than merely "having no placeholders left".
 *
 *  2. VERSION HISTORY. Successive generations append to ONE ordered, append-only chain. Every
 *     version is immutable once written — its bytes live in the governed DMS and are re-verified
 *     against the digest captured at commit — and any version stays readable and downloadable.
 *     Regenerating over a CONFIRM-LOCKED version is refused unless a named human states a reason,
 *     and never by the person whose sign-off is being unwound (server-enforced SoD).
 *
 *  3. STAGE BINDINGS. Which EMAIL_TEMPLATE a lifecycle stage notifies with is DATA on the
 *     EMAIL_TEMPLATE master, not code. This screen shows the effective binding per stage (an
 *     unbound stage is shown as such rather than hidden) and can record a stage transition, which
 *     renders and sends that template with the same exact substitutions.
 *
 * Governance language: a generated figure is DETERMINISTIC; the clause prose an AI may have drafted
 * keeps its advisory badge and its human confirm-lock on the Doc Generation screen.
 */

import { useEffect, useMemo, useState } from "react";
import {
  docStages, docVersions, docs, origination, fmt,
  type DocStageEvent, type DocVersion, type DocVersionChain, type DocVersionView,
  type StageBindingView,
} from "../api";
import { useApp } from "../app-context";
import {
  Badge, Button, Card, DeterministicBadge, EmptyState, Field, GovFlow, HumanBadge,
  ProvenanceBadge, Select, Tabs, useAsync,
} from "../ui";

type Tab = "generate" | "history" | "stages";

function tone(s?: string | null): string {
  if (s === "CONFIRMED" || s === "ISSUED" || s === "SENT") return "ok";
  if (s === "WITHDRAWN" || s === "FAILED" || s === "NOT_ENQUEUED") return "bad";
  if (s === "DRAFT" || s === "PENDING") return "info";
  return "";
}

/** Rendered snapshot pane, matching the proposal/document frames elsewhere in the app. */
function SnapshotPane({ html }: { html: string }) {
  return (
    <div
      style={{
        background: "#fff", border: "1px solid var(--line)", borderRadius: 10,
        padding: 16, maxHeight: 460, overflow: "auto", fontSize: 13,
      }}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

export default function DocVersions() {
  const { actor, notify, ref: ctxRef } = useApp();

  const apps = useAsync(() => origination.list(), []);
  const [ref, setRef] = useState<string>(ctxRef ?? "");
  const [tab, setTab] = useState<Tab>("generate");

  /* ── templates + chains for the selected deal ───────────────── */
  const templates = useAsync(() => docs.templates(), []);
  const [templateKey, setTemplateKey] = useState<string>("");
  const [reloadKey, setReloadKey] = useState(0);

  const chains = useAsync<DocVersionChain[]>(
    () => (ref ? docVersions.chains(ref) : Promise.resolve([] as DocVersionChain[])),
    [ref, reloadKey],
  );

  const [chainRef, setChainRef] = useState<string>("");
  useEffect(() => {
    const list = chains.data ?? [];
    if (!list.length) { setChainRef(""); return; }
    if (!list.some((c) => c.chainRef === chainRef)) setChainRef(list[0].chainRef);
  }, [chains.data, chainRef]);

  const selectedChain = (chains.data ?? []).find((c) => c.chainRef === chainRef);

  const versions = useAsync<DocVersion[]>(
    () => (chainRef ? docVersions.versions(chainRef) : Promise.resolve([] as DocVersion[])),
    [chainRef, reloadKey],
  );

  const [openVersion, setOpenVersion] = useState<number | null>(null);
  const [detail, setDetail] = useState<DocVersionView | null>(null);
  useEffect(() => {
    if (!chainRef || openVersion == null) { setDetail(null); return; }
    let live = true;
    docVersions.version(chainRef, openVersion)
      .then((v) => { if (live) setDetail(v); })
      .catch((e: any) => notify(e.message, true));
    return () => { live = false; };
  }, [chainRef, openVersion, reloadKey, notify]);

  /* ── generate ───────────────────────────────────────────────── */
  const [supersedeReason, setSupersedeReason] = useState("");
  const [genBusy, setGenBusy] = useState(false);

  const lockedChain = useMemo(
    () => (chains.data ?? []).find(
      (c) => c.locked && c.templateKey.toUpperCase() === templateKey.toUpperCase()),
    [chains.data, templateKey],
  );

  async function handleGenerate() {
    if (!ref || !templateKey) { notify("Select a deal and a template first.", true); return; }
    setGenBusy(true);
    try {
      const res = await docVersions.generate(
        ref,
        {
          templateKey,
          variables: {},
          ...(supersedeReason.trim() ? { supersedeReason: supersedeReason.trim() } : {}),
        },
        actor,
      );
      notify(
        `${res.chain.chainRef} — version ${res.version.version} committed`
        + (res.supersededLockedVersion ? " (superseded a confirm-locked version)" : ""),
      );
      setSupersedeReason("");
      setChainRef(res.chain.chainRef);
      setOpenVersion(res.version.version);
      setReloadKey((k) => k + 1);
      setTab("history");
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setGenBusy(false);
    }
  }

  /* ── stage bindings + transition ────────────────────────────── */
  const [jurisdiction, setJurisdiction] = useState("");
  const bindings = useAsync<StageBindingView[]>(
    () => docStages.bindings(jurisdiction || undefined), [jurisdiction]);
  const stageList = useAsync<string[]>(() => docStages.stages(), []);
  const [stage, setStage] = useState("");
  const [stageNote, setStageNote] = useState("");
  const [stageBusy, setStageBusy] = useState(false);
  const [stageReload, setStageReload] = useState(0);
  const stageHistory = useAsync<DocStageEvent[]>(
    () => (ref ? docStages.history(ref) : Promise.resolve([] as DocStageEvent[])), [ref, stageReload]);

  async function handleTransition() {
    if (!ref || !stage) { notify("Select a deal and a stage first.", true); return; }
    setStageBusy(true);
    try {
      const ev = await docStages.transition(ref, { stage, note: stageNote || undefined }, actor);
      notify(
        `Stage ${ev.stage} recorded — notification ${ev.notificationStatus ?? "n/a"}`
        + (ev.templateKey ? ` via ${ev.templateKey}` : " (no template bound)"),
        ev.notificationStatus === "FAILED" || ev.notificationStatus === "NOT_ENQUEUED",
      );
      setStageNote("");
      setStageReload((k) => k + 1);
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setStageBusy(false);
    }
  }

  const ledger = detail?.version.prepopulatedFields ?? {};
  const ledgerSources = detail?.version.fieldSources ?? {};
  const ledgerKeys = Object.keys(ledger);
  const overrides = (versions.data ?? []).filter((v) => v.supersedeReason);

  return (
    <div className="grid">
      <Card
        title="Documents · versions & stage notifications"
        sub="Pre-populated from the deal's own deterministic data · ordered append-only version chain in the governed DMS · per-stage e-mail templates bound as master data."
        right={<DeterministicBadge label="FIGURES QUOTED FROM SOURCE OF RECORD" />}
      >
        <GovFlow
          ai="AI DRAFTS CLAUSE PROSE"
          human="HUMAN CONFIRM-LOCKS"
          note="Pre-population supplies FIGURES only — deterministic, quoted verbatim from origination / risk / the credit decision. AI prose can neither supply nor move a figure."
        />
        <div className="cmp-controls">
          <Field label="Deal">
            <Select
              value={ref}
              onChange={(v) => { setRef(v); setChainRef(""); setOpenVersion(null); }}
              placeholder="— select deal —"
              options={(apps.data ?? []).map((a: any) => ({
                code: String(a.reference),
                label: `${a.reference} · ${a.counterpartyName} · ${a.status}`,
              }))}
            />
          </Field>
        </div>
        <Tabs
          tabs={[
            { key: "generate", label: "Generate" },
            { key: "history", label: "Version history" },
            { key: "stages", label: "Stage templates" },
          ]}
          active={tab}
          onChange={(k) => setTab(k as Tab)}
        />
      </Card>

      {!ref && (
        <Card>
          <EmptyState
            glyph="⧉"
            title="Select a deal"
            sub="Pick the deal whose documents you want to generate, version or notify on."
          />
        </Card>
      )}

      {/* ─────────────────────────────── generate ─────────────────────────────── */}
      {ref && tab === "generate" && (
        <Card
          title="Generate a pre-populated version"
          sub="Fills the template from the deal of record — facilities & sublimits, collateral & perfection, covenants, conditions precedent, DoA authority + named approver, rating & pricing — then commits it as the next immutable version of its chain."
          right={<DeterministicBadge />}
        >
          <Field label="Template" required>
            <Select
              value={templateKey}
              onChange={setTemplateKey}
              placeholder="— select template —"
              options={(templates.data ?? []).map((t: any) => ({
                code: String(t.recordKey),
                label: `${t.recordKey} · ${t.format ?? "DOCX"}`,
              }))}
            />
          </Field>

          {lockedChain && (
            <p className="muted">
              <b>Version {lockedChain.currentVersion} of {lockedChain.chainRef} is confirm-locked</b>
              {lockedChain.lockedBy ? ` by ${lockedChain.lockedBy}` : ""}. Regenerating supersedes a
              completed human sign-off, so a reason is required — and the server refuses it from the
              person who signed off (segregation of duties). The locked version is never deleted or
              altered; it stops being current and keeps its own audit trail.
            </p>
          )}

          <Field
            label="Supersede reason"
            hint="Required only when the current version is confirm-locked (minimum 10 characters). Recorded on the superseded version and in the audit trail."
          >
            <input
              type="text"
              value={supersedeReason}
              onChange={(e) => setSupersedeReason(e.target.value)}
              placeholder="e.g. Sanctioned amount revised by the committee on re-look"
            />
          </Field>

          <Button onClick={handleGenerate} busy={genBusy} disabled={!templateKey}>
            Generate &amp; commit version
          </Button>
        </Card>
      )}

      {/* ─────────────────────────────── history ─────────────────────────────── */}
      {ref && tab === "history" && (
        <>
          <Card title="Document chains on this deal" right={<DeterministicBadge label="APPEND-ONLY" />}>
            {(chains.data ?? []).length === 0 ? (
              <EmptyState
                glyph="⧉"
                title="No versioned document yet"
                sub="Generate a pre-populated version to start this deal's document chain."
              />
            ) : (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Chain</th><th>Template</th><th className="num">Versions</th><th>Current</th>
                      <th>Lock</th><th>Last generated</th><th />
                    </tr>
                  </thead>
                  <tbody>
                    {(chains.data ?? []).map((c) => (
                      <tr key={c.chainRef}>
                        <td className="mono">{c.chainRef}</td>
                        <td>{c.templateKey}</td>
                        <td className="num">{c.versionCount}</td>
                        <td>v{c.currentVersion}</td>
                        <td>
                          {c.locked
                            ? <HumanBadge label={`CONFIRM-LOCKED${c.lockedBy ? ` · ${c.lockedBy}` : ""}`} />
                            : <Badge kind="info">DRAFT</Badge>}
                        </td>
                        <td>{fmt.dateTime(c.lastGeneratedAt ?? undefined)}</td>
                        <td>
                          <Button onClick={() => { setChainRef(c.chainRef); setOpenVersion(c.currentVersion); }}>
                            Open
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {chainRef && (
            <Card
              title={`Versions of ${chainRef}`}
              sub="Immutable once written. A later generation appends a new version and stamps the supersede pointer on the previous one — nothing is edited, nothing is deleted."
              right={<DeterministicBadge label="IMMUTABLE · SHA-256 VERIFIED" />}
            >
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Version</th><th>Generated</th><th>By</th><th>Source doc @ commit</th>
                      <th>SHA-256</th><th className="num">Changed</th><th>State</th><th />
                    </tr>
                  </thead>
                  <tbody>
                    {(versions.data ?? []).map((v) => (
                      <tr key={v.id}>
                        <td><b>v{v.version}</b></td>
                        <td>{fmt.dateTime(v.generatedAt)}</td>
                        <td>{v.generatedBy}</td>
                        <td className="mono">
                          {/* sourceStatus is immutable — the status AT COMMIT. The live lock state
                              belongs to the chain (which re-reads it), so it is shown only on the
                              current version's row rather than restated per historic version. */}
                          #{v.sourceDocumentId} <Badge kind={tone(v.sourceStatus)}>{v.sourceStatus}</Badge>
                          {v.current && selectedChain?.locked ? (
                            <> <HumanBadge label={`NOW CONFIRM-LOCKED${selectedChain.lockedBy ? ` · ${selectedChain.lockedBy}` : ""}`} /></>
                          ) : null}
                        </td>
                        <td className="mono" title={v.contentSha256}>{v.contentSha256.slice(0, 12)}…</td>
                        <td className="num">{v.changedFields?.length ?? 0}</td>
                        <td>
                          {v.current
                            ? <Badge kind="ok">CURRENT</Badge>
                            : <Badge>SUPERSEDED → v{v.supersededByVersion}</Badge>}
                        </td>
                        <td>
                          <Button onClick={() => setOpenVersion(v.version)}>View</Button>{" "}
                          <Button onClick={() => docVersions.download(chainRef, v.version, actor, notify)}>
                            Download
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {overrides.length > 0 && (
                <div style={{ marginTop: 10 }}>
                  <small className="prov">Confirm-lock overrides on this chain:</small>
                  <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
                    {overrides.map((v) => (
                      <li key={v.id} className="muted">
                        v{v.version} — superseded by {v.supersededBy} on{" "}
                        {fmt.dateTime(v.supersededAt ?? undefined)}, overriding the sign-off of{" "}
                        {v.supersededLockConfirmedBy}: “{v.supersedeReason}”
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </Card>
          )}

          {detail && (
            <div className="grid cols-2">
              <Card
                title={`v${detail.version.version} — deterministic field ledger`}
                sub={detail.version.changeSummary ?? ""}
                right={
                  detail.bytesIntact
                    ? <DeterministicBadge label="DMS BYTES VERIFIED" />
                    : <Badge kind="bad">DMS DIGEST MISMATCH</Badge>
                }
              >
                {ledgerKeys.length === 0 ? (
                  <div className="muted">No pre-populated field recorded on this version.</div>
                ) : (
                  <div className="table-scroll">
                    <table>
                      <thead>
                        <tr><th>Field</th><th>Value</th><th>Source of record</th></tr>
                      </thead>
                      <tbody>
                        {ledgerKeys.map((k) => (
                          <tr key={k}>
                            <td className="mono">
                              {k}
                              {detail.version.changedFields?.includes(k)
                                ? <> <Badge kind="info">CHANGED</Badge></>
                                : null}
                            </td>
                            <td className="mono">{String(ledger[k])}</td>
                            <td className="muted">{ledgerSources[k] ?? "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>

              {/* FOUND BY SWEEP. This card carried a flat AI chip over the clause prose, asserted
                  over EVERY rendered snapshot — including one whose clauses all came from the
                  DOC_TEMPLATE / TNC masters, which is what a document gets under ANY configuration
                  unless addClause's advisory polish actually ran. GeneratedDocument answers this
                  with isModelAuthored() (derived from each clause row's own llmDrafted), but a
                  committed DocumentVersion snapshots html + clauseOrder, NOT the clause bodies, so
                  the version endpoint cannot answer it and must not invent an answer from the
                  source document, which has moved on since the commit. PROVENANCE NOT STATED is
                  the honest third state; the snapshot's own footer carries the per-document claim. */}
              <Card
                title={`v${detail.version.version} — rendered snapshot`}
                right={<ProvenanceBadge />}
              >
                {detail.version.html
                  ? <SnapshotPane html={detail.version.html} />
                  : <div className="muted">No rendered snapshot on this version.</div>}
              </Card>
            </div>
          )}
        </>
      )}

      {/* ─────────────────────────────── stages ─────────────────────────────── */}
      {ref && tab === "stages" && (
        <>
          <Card
            title="Stage → e-mail template bindings"
            sub="A template declares the stages it serves in its own EMAIL_TEMPLATE master payload (stage / stages), so binding is a maker-checker master edit — never a code change. An unbound stage is shown as such rather than hidden."
            right={<DeterministicBadge label="MASTER-DRIVEN" />}
          >
            <Field label="Jurisdiction (optional)" hint="A jurisdiction-specific binding wins over the shared default.">
              <input
                type="text"
                value={jurisdiction}
                onChange={(e) => setJurisdiction(e.target.value)}
                placeholder="e.g. IN-RBI"
              />
            </Field>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr><th>Stage</th><th>Template</th><th>Binding</th><th>Subject</th></tr>
                </thead>
                <tbody>
                  {(bindings.data ?? []).map((b) => (
                    <tr key={b.stage}>
                      <td className="mono">{b.stage}</td>
                      <td>{b.templateKey ?? <span className="muted">— unbound —</span>}</td>
                      <td><Badge kind={b.bindingSource === "NONE" ? "" : "ok"}>{b.bindingSource}</Badge></td>
                      <td className="muted">{b.subject ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card
            title="Record a stage transition"
            sub="Renders and sends the stage's bound template with the same exact substitutions the document pre-population uses. The stage advance is the business fact and is persisted whether or not delivery succeeds."
            right={<HumanBadge label="NAMED ACTOR" />}
          >
            <div className="cmp-controls">
              <Field label="Stage" required>
                <Select
                  value={stage}
                  onChange={setStage}
                  placeholder="— select stage —"
                  options={(stageList.data ?? []).map((s) => ({ code: s, label: s }))}
                />
              </Field>
              <Field label="Note (optional)">
                <input
                  type="text"
                  value={stageNote}
                  onChange={(e) => setStageNote(e.target.value)}
                  placeholder="Free-text note carried into the notification as {{note}}"
                />
              </Field>
            </div>
            <Button onClick={handleTransition} busy={stageBusy} disabled={!stage}>
              Record transition &amp; notify
            </Button>
          </Card>

          <Card title="Stage history" sub="Append-only; newest first.">
            {(stageHistory.data ?? []).length === 0 ? (
              <EmptyState glyph="◴" title="No stage transition recorded" sub="Record one above." />
            ) : (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>When</th><th>Stage</th><th>From</th><th>Template</th>
                      <th>Binding</th><th>Notification</th><th>Subject</th><th>Actor</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(stageHistory.data ?? []).map((e) => (
                      <tr key={e.id}>
                        <td>{fmt.dateTime(e.createdAt)}</td>
                        <td><b>{e.stage}</b></td>
                        <td className="muted">{e.previousStage ?? "—"}</td>
                        <td>{e.templateKey ?? <span className="muted">— unbound —</span>}</td>
                        <td><Badge kind={e.bindingSource === "NONE" ? "" : "ok"}>{e.bindingSource}</Badge></td>
                        <td>
                          <Badge kind={tone(e.notificationStatus)}>{e.notificationStatus ?? "—"}</Badge>
                          {e.notificationTransport ? <span className="muted"> · {e.notificationTransport}</span> : null}
                          {e.failureReason ? <div className="muted">{e.failureReason}</div> : null}
                        </td>
                        <td className="muted">{e.renderedSubject ?? "—"}</td>
                        <td>{e.actor}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
