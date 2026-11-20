/**
 * AI Governance admin — flip individual AI capabilities on/off, globally or for a specific
 * jurisdiction. Every change goes through the same maker-checker SoD as any other master record:
 * a proposal lands as a PENDING_APPROVAL AI_GOVERNANCE record and a different person must approve.
 *
 * The API blocks a disabled capability's endpoint server-side with a 403, so "AI off" is
 * enforcement, not UI discipline. The UI follows it: after an approval this screen drops every
 * service's governance cache and calls ctx.refreshAi(), so a wholly-AI screen (Credit Intel) leaves
 * the navigation and the AI controls on every other screen disable at once — without a reload.
 */
import { useMemo, useState } from "react";
import { config, governance, masters } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Card, type Col, DataTable, Field, GateButton, KeyValue, NavLink, Notice, PageHeader,
  PendingApprovals, Select, StatusChip, useAction, useAsync, useFocus,
} from "../ui";
import { CAPABILITY_CONTROLS, isScreen, SCREENS, screenMeta } from "../screens";

// masters.approve / reject do not yet forward the checker's note (the endpoint takes ?comment=);
// typed with the optional third argument so the note is passed the moment api.ts forwards it.
const approveMaster: (id: number, actor: string, comment?: string) => Promise<any> = masters.approve;
const rejectMaster: (id: number, actor: string, comment?: string) => Promise<any> = masters.reject;

type Capability = { key: string; description?: string; source?: string; enabled: boolean };

/** The screens a capability gates: the registry's aiCapability, plus every control keyed to it. */
function gatedScreens(key: string): string[] {
  const out = new Set<string>(SCREENS.filter((s) => s.aiCapability === key && s.nav).map((s) => s.key));
  for (const [control, cap] of Object.entries(CAPABILITY_CONTROLS)) {
    const screen = control.split(".")[0];
    if (cap === key && isScreen(screen)) out.add(screen);
  }
  return Array.from(out);
}

const INFO = (
  <>
    Every governed AI capability is an <b>AI_GOVERNANCE</b> master record. Switching one off is a
    proposal: it takes effect only after a different person approves it (maker-checker, like every
    master change). Once approved, the capability's endpoints refuse the call server-side (HTTP 403)
    and the screens stop offering it — a wholly-AI screen leaves the navigation, while screens that
    also carry human gates or figures of record stay reachable with only their AI controls disabled.
    A jurisdiction override layers on top of the default record and applies only to deals in that
    jurisdiction; the default applies everywhere else. If the configuration service cannot be
    reached, services fall back to enabled.
  </>
);

export default function Governance() {
  const { actor, refreshAi } = useApp();
  const { run, busy } = useAction();
  const jurisdictions = useAsync(() => config.jurisdictions(), []);
  const [jurisdiction, setJurisdiction] = useState<string>("");
  const resolved = useAsync(() => governance.resolved(jurisdiction || undefined), [jurisdiction]);
  const pending = useAsync(
    () => masters.pending().then((rows: any[]) => rows.filter((r) => r.masterType === "AI_GOVERNANCE")),
    []);
  const [focused, setFocused] = useState<string | undefined>(undefined);
  useFocus("capability", setFocused);

  const caps: Capability[] = useMemo(
    () => Object.entries(resolved.data?.capabilities || {}).map(([key, v]: [string, any]) => ({ key, ...v })),
    [resolved.data]);
  const scope = jurisdiction || null;
  const pendingFor = (key: string) =>
    (pending.data || []).find((r: any) => r.recordKey === key && (r.jurisdiction || null) === scope);

  const reloadAll = () => { pending.reload(); resolved.reload(); };

  // Maker lane: submit the toggle for approval. It lands as PENDING_APPROVAL and a DIFFERENT person
  // must approve it below — same SoD as every other master change. No self-approval shortcut.
  function propose(c: Capability) {
    const enable = !c.enabled;
    const where = scope ?? "all jurisdictions (default record)";
    return run((input) => masters.submit("AI_GOVERNANCE", {
      recordKey: c.key, jurisdiction: scope, payload: { enabled: enable },
      comment: String(input?.rationale ?? "").trim() || undefined,
    }, actor), {
      confirm: {
        title: `${enable ? "Enable" : "Disable"} ${c.key} — submit for approval`,
        tone: enable ? "default" : "danger",
        confirmLabel: "Submit for approval",
        body: <>
          {enable
            ? <>Re-enabling <span className="ref">{c.key}</span> for {where} restores its endpoints and controls.</>
            : <>Disabling <span className="ref">{c.key}</span> for {where} makes its endpoints refuse the call (HTTP 403) and
              disables its controls on {gatedScreens(c.key).map((k) => screenMeta(k)?.label ?? k).join(", ") || "the screens that host it"}.</>}
          {" "}Nothing changes until a different person approves.
        </>,
        fields: [{ name: "rationale", label: "Rationale", kind: "textarea", required: true }],
      },
      success: (rec: any) => (rec?.status === "PENDING_APPROVAL"
        ? `${c.key} → ${enable ? "ENABLE" : "DISABLE"} submitted for approval — a different person must approve it`
        : `${c.key} ${enable ? "enabled" : "disabled"} (status ${rec?.status ?? "unknown"})`),
      reload: pending.reload,
    });
  }

  const cols: Col<Capability>[] = [
    { key: "key", header: "Capability", nowrap: true, render: (c) => <span className="ref">{c.key}</span>, value: (c) => c.key },
    { key: "description", header: "Description", value: (c) => c.description ?? "" },
    {
      key: "gates", header: "Screens it gates", sortable: false, csv: false,
      render: (c) => {
        const keys = gatedScreens(c.key);
        return keys.length === 0 ? <span className="muted">—</span> : (
          <span className="row gap-6">
            {keys.map((k) => <NavLink key={k} to={k} kind="chip" showDisabled>{screenMeta(k)?.label ?? k}</NavLink>)}
          </span>
        );
      },
      value: (c) => gatedScreens(c.key).join(" "),
    },
    { key: "source", header: "Source", nowrap: true, render: (c) => <Badge kind="info">{String(c.source ?? "—").replace(/_/g, " ")}</Badge>, value: (c) => c.source ?? "" },
    { key: "enabled", header: "State", nowrap: true, render: (c) => <StatusChip status={c.enabled ? "ENABLED" : "DISABLED"} />, value: (c) => (c.enabled ? "ENABLED" : "DISABLED") },
    {
      key: "_act", header: "", sortable: false, filterable: false, csv: false,
      render: (c) => {
        const p = pendingFor(c.key);
        return (
          <span className="row gap-6">
            {p && <StatusChip status="PENDING_APPROVAL"
              label={`PENDING · ${p.payload?.enabled ? "ENABLE" : "DISABLE"}`} title={`Submitted by ${p.maker}`} />}
            <GateButton size="sm" kind={c.enabled ? "danger" : "ghost"} busy={busy} allowed={!p}
              reason={p ? `A proposal by ${p.maker} is already pending approval` : null}
              onClick={() => propose(c)}>
              {c.enabled ? "Disable…" : "Enable…"}
            </GateButton>
          </span>
        );
      },
    },
  ];

  const focusedCap = focused ? caps.find((c) => c.key === focused) : undefined;

  return (
    <div className="stack">
      <PageHeader lanes={["human"]} laneLabels={{ human: "MAKER-CHECKER" }} info={INFO}
        context={
          <Field label="Jurisdiction scope" hint="Default edits the record that applies everywhere; a jurisdiction layers an override.">
            <Select value={jurisdiction} onChange={setJurisdiction} placeholder="Default (all jurisdictions)" autoSingle={false}
              options={(jurisdictions.data ?? []).map((j: any) => ({ code: String(j.code), label: `${j.code} · ${j.name}` }))} />
          </Field>
        }
        actions={<>
          <NavLink to="llmconfig" kind="chip">LLM Configuration</NavLink>
          <NavLink to="llmusage" kind="chip">LLM Usage</NavLink>
        </>} />

      <Card title="Pending approvals">
        <PendingApprovals
          title="AI capability toggles"
          items={pending.data ?? []}
          loading={pending.loading}
          error={pending.error}
          rowKey={(r: any) => String(r.id)}
          maker={(r: any) => r.maker}
          describe={(r: any) => ({
            title: <><span className="ref">{r.recordKey}</span> → {r.payload?.enabled ? "ENABLE" : "DISABLE"}</>,
            subtitle: r.jurisdiction ? `override · ${r.jurisdiction}` : "default record",
            submittedAt: r.makerAt ?? r.createdAt,
            rationale: r.comment ?? undefined,
          })}
          renderDiff={(r: any) => {
            const sameScope = (r.jurisdiction || null) === scope;
            const now = sameScope ? caps.find((c) => c.key === r.recordKey) : undefined;
            return (
              <KeyValue items={[
                ["Capability", <span className="ref">{r.recordKey}</span>],
                ["Scope", r.jurisdiction ? `${r.jurisdiction} (override)` : "All jurisdictions (default record)"],
                ["Now", now ? <StatusChip status={now.enabled ? "ENABLED" : "DISABLED"} />
                  : <span className="muted">Select the {r.jurisdiction ?? "default"} scope above to see its current state</span>],
                ["On approval", <StatusChip status={r.payload?.enabled ? "ENABLED" : "DISABLED"} />],
                ["Screens affected", gatedScreens(r.recordKey).map((k) => screenMeta(k)?.label ?? k).join(", ") || "—"],
              ]} />
            );
          }}
          onApprove={async (r: any, note) => {
            await approveMaster(r.id, actor, note);
            // Drop every AI service's governance cache, then re-read the map the shell gates on, so
            // the toggle is live in the API and in this browser's navigation at once.
            await governance.invalidateCaches();
            await refreshAi();
          }}
          onReject={(r: any, reason) => rejectMaster(r.id, actor, reason)}
          reload={reloadAll}
          empty="No capability toggle is waiting for approval."
        />
      </Card>

      <Card title="AI capabilities"
        sub="Switch a capability off to block its endpoints and disable its controls. Re-enabling restores both.">
        <div className="row mb-8"><Badge kind="info">SCOPE · {jurisdiction || "DEFAULT"}</Badge></div>
        {focused && !resolved.loading && (focusedCap
          ? <Notice kind="info" title={<><span className="ref">{focusedCap.key}</span> · {focusedCap.enabled ? "enabled" : "disabled"} in this scope</>}>
              {focusedCap.description}
            </Notice>
          : resolved.data && <Notice kind="warn">Capability {focused} is not a governed AI capability.</Notice>)}
        <AsyncState q={resolved} what="AI capabilities" isEmpty={() => caps.length === 0}
          empty={{ title: "No capabilities resolved", sub: "The configuration service returned no governed AI capability." }}>
          {() => (
            <DataTable id="ai-governance-capabilities" columns={cols} rows={caps} rowKey={(c) => c.key}
              initialPageSize={25}
              rowClassName={(c) => (c.key === focused ? "is-selected" : undefined)} />
          )}
        </AsyncState>
      </Card>
    </div>
  );
}
