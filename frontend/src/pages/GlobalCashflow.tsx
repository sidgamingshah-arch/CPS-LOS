import { useMemo, useState } from "react";
import { fmt, globalCashflow, initiation } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Button, Card, type Col, DataTable, DeterministicBadge, EmptyState, EntityPicker, NavLink, Notice,
  PageHeader, RefusalNotice, Stat, StatGrid, SubjectLink, useAction, useAsync, useCounterparty, useFocus,
} from "../ui";

/**
 * Global / combined cash-flow (relationship consolidated debt-service). Consolidates each group
 * member's latest CONFIRMED spread (revenue, EBITDA proxy, CFO, total debt service) into a
 * combined coverage view with a per-member contribution breakdown. Every figure is a
 * DETERMINISTIC sum the server computed from the members' confirmed spreads — a read-side
 * consolidation that never moves any member's spread, rating or exposure. The UI quotes the
 * server's figures verbatim and never re-sums them (contract §8.6).
 */

/** The server labels a run whose members report different currencies "MIXED". */
const MIXED = "MIXED";

const ratio = (v: number | null | undefined) => (v == null ? "—" : `${fmt.num(Number(v), 2)}x`);

export default function GlobalCashflow() {
  const ctx = useApp();
  const act = useAction();
  // initiation.listGroups swallows its own failure (api.ts is foundation-owned), so an empty list
  // renders a "none were listed" notice, never a "none exist" claim.
  const groups = useAsync(() => initiation.listGroups(), []);
  const { cp } = useCounterparty();
  const [pick, setPick] = useState<string | null>(null);
  useFocus("group", (g) => setPick(g));

  const groupList = (groups.data ?? []) as any[];
  // Default: the active counterparty's tagged group (contract §2.3); a pick always wins.
  const cpGroupRef = useMemo(() => {
    if (cp?.groupId == null) return undefined;
    return groupList.find((g) => String(g.id) === String(cp.groupId))?.reference as string | undefined;
  }, [cp?.groupId, groupList]);
  const groupRef = pick ?? cpGroupRef ?? null;
  const group = groupList.find((g) => g.reference === groupRef);

  const history = useAsync(
    () => (groupRef ? globalCashflow.list(groupRef) : Promise.resolve([] as any[])),
    [groupRef],
  );
  const runs = useMemo(
    () => [...((history.data ?? []) as any[])].sort((a, b) => String(b.createdAt ?? "").localeCompare(String(a.createdAt ?? ""))),
    [history.data],
  );
  const [openRef, setOpenRef] = useState<string | null>(null);
  // The latest run opens on group select; clicking a history row opens that run instead.
  const current = runs.find((r) => r.gcfRef === openRef) ?? runs[0] ?? null;

  const consolidate = () => {
    if (!groupRef) return;
    act.run(() => globalCashflow.assemble(groupRef, ctx.actor), {
      confirm: {
        title: `Consolidate cash-flow · ${group?.name ?? groupRef}`,
        body: "Creates a new consolidation run from each member's latest confirmed spread. Earlier runs are kept; no member's spread, rating or exposure is changed.",
        confirmLabel: "Create run",
      },
      success: (a: any) => `Consolidated ${a.gcfRef} · ${a.membersIncluded}/${a.membersConsidered} member(s)`,
      reload: history.reload,
      onDone: (a: any) => setOpenRef(a?.gcfRef ?? null),
    });
  };

  const items = groupList.map((g) => ({
    id: String(g.reference), label: String(g.name ?? g.reference), sublabel: String(g.reference),
    meta: g.country ? String(g.country) : undefined,
  }));

  return (
    <div className="grid">
      <PageHeader lanes={["det"]}
        context={
          <div className="row gap-6">
            <EntityPicker label="Borrower group" items={items} value={groupRef}
              onChange={(id) => { setPick(id); setOpenRef(null); }}
              loading={groups.loading && groupList.length === 0} placeholder="Select a borrower group" />
            {groupRef && <NavLink to="groups" kind="chip" opts={{ focus: `group:${groupRef}` }}>Borrower Groups →</NavLink>}
          </div>
        }
        actions={<Button onClick={consolidate} busy={act.busy} disabled={!groupRef}>Consolidate cash-flow…</Button>} />

      {act.refusal && <RefusalNotice message={act.refusal} />}

      {!groupRef ? (
        groups.loading ? null : groupList.length === 0 ? (
          <Notice kind="warn" title="No borrower groups were listed">
            Groups are created and tagged on <NavLink to="groups">Borrower Groups</NavLink>; a consolidation needs one.
          </Notice>
        ) : (
          <Card title="Combined coverage">
            <EmptyState glyph="◴" title="Choose a borrower group"
              sub="Pick a group in the Borrower group picker above. The active counterparty's group opens by default."
              action={<NavLink to="groups" kind="button">Open Borrower Groups</NavLink>} />
          </Card>
        )
      ) : (
        <AsyncState q={history} what="consolidation runs" isEmpty={() => runs.length === 0}
          empty={{
            title: "No consolidation yet",
            sub: `${group?.name ?? groupRef} has no consolidation run. Consolidating reads each member's latest confirmed spread.`,
            action: <Button onClick={consolidate} busy={act.busy}>Consolidate cash-flow…</Button>,
          }}>
          {() => (
            <>
              {current && <Coverage run={current} />}
              <Card title="Consolidation history" sub={`${runs.length} run(s) for ${group?.name ?? groupRef}. Select a run to open it.`}>
                <DataTable id="gcf-history" columns={historyCols} rows={runs} rowKey={(a: any) => String(a.gcfRef)}
                  onRowClick={(a: any) => setOpenRef(a.gcfRef)}
                  rowClassName={(a: any) => (current && a.gcfRef === current.gcfRef ? "is-selected" : undefined)} />
              </Card>
            </>
          )}
        </AsyncState>
      )}
    </div>
  );
}

const historyCols: Col<any>[] = [
  { key: "gcfRef", header: "Run", nowrap: true, render: (a) => <span className="ref">{a.gcfRef}</span> },
  { key: "members", header: "Members", align: "right", render: (a) => `${a.membersIncluded}/${a.membersConsidered}`, value: (a) => a.membersIncluded ?? 0 },
  { key: "combinedCfo", header: "Combined CFO", align: "right", nowrap: true,
    render: (a) => (a.currency === MIXED ? <span className="muted">not quoted</span> : fmt.money(a.combinedCfo, a.currency ?? "")), value: (a) => a.combinedCfo ?? 0 },
  { key: "combinedDebtService", header: "Combined debt service", align: "right", nowrap: true,
    render: (a) => (a.currency === MIXED ? <span className="muted">not quoted</span> : fmt.money(a.combinedDebtService, a.currency ?? "")), value: (a) => a.combinedDebtService ?? 0 },
  { key: "combinedDscr", header: "Combined DSCR", align: "right", nowrap: true,
    render: (a) => (a.currency === MIXED ? <span className="muted">not quoted</span> : ratio(a.combinedDscr)), value: (a) => a.combinedDscr ?? 0 },
  { key: "currency", header: "Currency", nowrap: true, render: (a) => a.currency ?? "—" },
  { key: "createdBy", header: "By", nowrap: true, render: (a) => a.createdBy ?? "—" },
  { key: "createdAt", header: "When", nowrap: true, render: (a) => fmt.dateTime(a.createdAt), value: (a) => a.createdAt ?? "" },
];

function Coverage({ run }: { run: any }) {
  const ctx = useApp();
  const mixed = run.currency === MIXED;
  const ccy = mixed ? "" : (run.currency ?? "");
  const quoted = (v: number) => (mixed ? "not quoted" : fmt.money(v, ccy));
  const warnings = (run.warnings ?? []) as string[];
  // portfolio-service now combines in ONE currency: a member in another currency is converted at
  // limit-service's governed FX (its combinedCurrency / fxRate / *Combined figures), and a member with no
  // rate — or no currency while others state one — is EXCLUDED and named. The FX disclosure sentence
  // ("Combined in X at limit-service's governed FX …") is a fact of the run, not a skipped member.
  const fxNotes = warnings.filter((w) => w.startsWith("Combined in "));
  const memberNotes = warnings.filter((w) => !w.startsWith("Combined in "));
  const members = (run.members ?? []) as any[];
  const converted = members.filter((m) => m.combinedCurrency && m.fxRate != null);

  const memberCols: Col<any>[] = [
    { key: "ref", header: "Member", nowrap: true, render: (r) => <SubjectLink type="Counterparty" id={r.ref} />, value: (r) => r.ref ?? "" },
    { key: "name", header: "Name", render: (r) => r.name ?? "—" },
    { key: "applicationRef", header: "Deal", nowrap: true,
      render: (r) => (r.applicationRef ? <SubjectLink type="Application" id={r.applicationRef} /> : "—"), value: (r) => r.applicationRef ?? "" },
    { key: "revenue", header: "Revenue", align: "right", nowrap: true, render: (r) => fmt.money(r.revenue, r.currency ?? ""), value: (r) => r.revenue ?? 0 },
    { key: "ebitda", header: "EBITDA (proxy)", align: "right", nowrap: true, render: (r) => fmt.money(r.ebitda, r.currency ?? ""), value: (r) => r.ebitda ?? 0 },
    { key: "cfo", header: "CFO", align: "right", nowrap: true, render: (r) => fmt.money(r.cfo, r.currency ?? ""), value: (r) => r.cfo ?? 0 },
    { key: "debtService", header: "Debt service", align: "right", nowrap: true, render: (r) => fmt.money(r.debtService, r.currency ?? ""), value: (r) => r.debtService ?? 0 },
    { key: "dscr", header: "DSCR (CFO ÷ debt service)", align: "right", nowrap: true, render: (r) => ratio(r.dscr), value: (r) => r.dscr ?? 0 },
    ...(converted.length > 0 ? [{
      key: "combined", header: `CFO · debt service in ${ccy || "the combined currency"}`, align: "right" as const, nowrap: true,
      sortable: false, filterable: false,
      render: (r: any) => (r.combinedCurrency && r.fxRate != null
        ? <span title={`Converted at limit-service's governed FX: 1 ${r.currency} = ${r.fxRate} ${r.combinedCurrency}`}>
            {fmt.money(r.cfoCombined, r.combinedCurrency)} · {fmt.money(r.debtServiceCombined, r.combinedCurrency)}
            <span className="small muted"> at {r.fxRate}</span>
          </span>
        : <span className="muted" title="Already in the combined currency; added as reported">as reported</span>),
    }] : []),
    { key: "links", header: "Open", sortable: false, filterable: false, csv: false, render: (r) => (r.applicationRef ? (
      <div className="row gap-6 nowrap">
        <NavLink to="spreading" deal={r.applicationRef}>Spreading</NavLink>
        <NavLink to="customer360" deal={r.applicationRef}>Customer-360</NavLink>
      </div>
    ) : <span className="muted">—</span>) },
  ];

  return (
    <Card title="Combined coverage"
      sub={`${run.gcfRef} · ${run.groupName ?? run.groupReference} · ${run.membersIncluded} of ${run.membersConsidered} member(s) included · ${run.currency ?? "no currency stated"} · by ${run.createdBy ?? "—"} ${fmt.dateTime(run.createdAt)}`}
      right={<DeterministicBadge label="DETERMINISTIC · CONSOLIDATED" />}>
      <div className="stack">
        {mixed && (
          <Notice kind="warn" title="Mixed-currency total — not quoted">
            The members report different currencies, so the combined figures and combined DSCR are not quoted. See the members below, each in its own currency.
          </Notice>
        )}
        <StatGrid>
          <Stat label="Combined revenue" value={quoted(run.combinedRevenue)} />
          <Stat label="Combined EBITDA (proxy)" value={quoted(run.combinedEbitda)} />
          <Stat label="Combined CFO" value={quoted(run.combinedCfo)} />
          <Stat label="Combined debt service" value={quoted(run.combinedDebtService)} />
          <Stat label="Combined DSCR" value={mixed ? "not quoted" : ratio(run.combinedDscr)} />
        </StatGrid>
        {!mixed && (
          <div className="small muted">
            Combined DSCR = combined CFO ÷ combined debt service ={" "}
            <span className="mono">{fmt.money(run.combinedCfo, ccy)} ÷ {fmt.money(run.combinedDebtService, ccy)} = {fmt.num(Number(run.combinedDscr), 4)}x</span>.
            Debt service = interest expense + current-portion LTD. The response states no DSCR threshold, so coverage is shown untoned.
          </div>
        )}
        {fxNotes.length > 0 && (
          <Notice kind="info" lane="det" laneLabel="GOVERNED FX" title={`Combined in ${ccy} at governed FX`}>
            {fxNotes.map((n) => (/[.!?]$/.test(n) ? n : `${n}.`)).join(" ")} Each converted member shows its rate and its converted CFO and debt service below.
          </Notice>
        )}
        {memberNotes.length > 0 && (
          <Notice kind="warn" title="Members skipped or excluded from the combined figures">
            <ul>{memberNotes.map((w, i) => <li key={i}>{w}</li>)}</ul>
          </Notice>
        )}
        <DataTable id="gcf-members" columns={memberCols} rows={run.members ?? []} rowKey={(r: any) => String(r.ref)}
          empty={<EmptyState glyph="◴" title="No member had a confirmed spread"
            sub="A member contributes once its latest live deal has a confirmed spread."
            action={<NavLink to="spreading" kind="button">Open Financial Spreading</NavLink>} />} />
        <div className="small muted">
          Every member figure is quoted verbatim from that member&apos;s confirmed spread; nothing here writes back.
          {ctx.ref && <> See also <NavLink to="projections" opts={{ focus: "tab:consolidated" }}>consolidated projections</NavLink> for {ctx.ref}.</>}
        </div>
      </div>
    </Card>
  );
}
