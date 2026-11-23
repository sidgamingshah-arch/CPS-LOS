import { type ReactNode, useMemo, useState } from "react";
import { origination } from "../api";
import { useApp } from "../app-context";
import { subjectTypeLabel } from "../screens";
import {
  EntityPicker, type EntityPickerItem, Field, NavLink, Select, SubjectLink, useAsync, useCounterparty, useCounterparties,
  useDeals,
} from "../ui";

/**
 * Shared subject helpers for the Monitor record screens (Reviews & Renewals (SRM), Visits & Monitoring Reports,
 * Escrow Monitoring). A record's subject is chosen from context — a counterparty, a deal, one of a
 * deal's facilities, or its exposure — never typed as free text, and is rendered as a link to the
 * screen that holds it. Imported only by limits-monitoring pages.
 */

/** Which picker a stored subject-type code uses. */
export type SubjectKind = "counterparty" | "deal" | "facility" | "exposure";

export type SubjectType = { code: string; kind: SubjectKind };

/** Deal options in the contract's format: `HLX-2026-XXXXXX · <Counterparty> · <STATUS>`. */
export function dealItems(deals: any[]): EntityPickerItem[] {
  return deals.map((d) => ({
    id: String(d.reference), label: String(d.reference), sublabel: d.counterpartyName ?? undefined,
    meta: d.status ? String(d.status).replace(/_/g, " ") : undefined,
  }));
}

export function counterpartyItems(cps: any[]): EntityPickerItem[] {
  return cps.map((c) => ({
    id: String(c.reference ?? c.id), label: String(c.legalName ?? c.reference ?? c.id), sublabel: c.reference ?? undefined,
    meta: [c.recordType, c.lifecycleStatus].filter(Boolean).join(" · ") || undefined,
  }));
}

/** The default subject for a kind: the active counterparty, or the active deal. */
export function useContextSubject(kind: SubjectKind | undefined): string | null {
  const ctx = useApp();
  const { cpRef, cp } = useCounterparty();
  if (kind === "counterparty") return cp ? String(cp.reference ?? cp.id) : (cpRef ?? null);
  if (kind === "deal" || kind === "exposure") return ctx.ref ?? null;
  return null;
}

/**
 * Subject-type select + the matching picker. `value` is the chosen subject reference, or null to
 * use the context default (the caller resolves it with useContextSubject). A facility is picked
 * from a deal's proposed facilities; the deal defaults to the active deal.
 */
export function SubjectPicker({ types, type, onType, value, onValue, error }: {
  types: SubjectType[];
  type: string;
  onType: (code: string) => void;
  value: string | null;
  onValue: (ref: string | null) => void;
  error?: string | null;
}) {
  const ctx = useApp();
  const kind = types.find((t) => t.code === type)?.kind ?? "counterparty";
  const { deals, loading: dealsLoading } = useDeals();
  const { counterparties, loading: cpLoading } = useCounterparties();
  const [dealPick, setDealPick] = useState<string | null>(null);
  const facilityDeal = dealPick ?? ctx.ref ?? null;
  const facilities = useAsync(
    () => (kind === "facility" && facilityDeal ? origination.facilities(facilityDeal) : Promise.resolve([] as any[])),
    [kind, facilityDeal],
  );
  const facilityItems = useMemo(() => ((facilities.data ?? []) as any[]).map((f) => ({
    id: String(f.reference), label: String(f.reference),
    sublabel: [String(f.facilityType ?? "").replace(/_/g, " "), f.currency].filter(Boolean).join(" · ") || undefined,
    meta: f.primary ? "PRIMARY" : undefined,
  })), [facilities.data]);

  return (
    <>
      <Field label="Subject type">
        <Select value={type} onChange={(v) => { onType(v); onValue(null); }} autoSingle={false}
          options={types.map((t) => ({ code: t.code, label: subjectTypeLabel(t.code) }))} />
      </Field>
      {kind === "counterparty" && (
        <Picked error={error}>
          <EntityPicker label="Counterparty" items={counterpartyItems(counterparties)} value={value} onChange={(id) => onValue(id)}
            loading={cpLoading && counterparties.length === 0} placeholder="Select a counterparty" />
        </Picked>
      )}
      {(kind === "deal" || kind === "exposure") && (
        <Picked error={error}>
          <EntityPicker label={kind === "exposure" ? "Exposure (deal)" : "Deal"} items={dealItems(deals)} value={value}
            onChange={(id) => onValue(id)} recentIds={ctx.recentDeals}
            loading={dealsLoading && deals.length === 0} placeholder="Select a deal" />
        </Picked>
      )}
      {kind === "facility" && (
        <>
          <Picked>
            <EntityPicker label="Deal" items={dealItems(deals)} value={facilityDeal} onChange={(id) => { setDealPick(id); onValue(null); }}
              recentIds={ctx.recentDeals} loading={dealsLoading && deals.length === 0} placeholder="Select a deal" />
          </Picked>
          <Picked error={error ?? (facilities.error ? `Couldn't load the deal's facilities — ${facilities.error}` : null)}>
            <EntityPicker label="Facility" items={facilityItems} value={value} onChange={(id) => onValue(id)} disabled={!facilityDeal}
              loading={facilities.loading} placeholder={facilityDeal ? "Select a facility" : "Choose a deal first"} />
          </Picked>
        </>
      )}
    </>
  );
}

/** An EntityPicker carries its own label; the validation message sits under it (not in a <label>). */
function Picked({ error, children }: { error?: string | null; children: ReactNode }) {
  return (
    <div className="field">
      {children}
      {error && <span className="field-error" role="alert">{error}</span>}
    </div>
  );
}

/**
 * A stored subject, labelled with its canonical type and linked to the screen that holds it. A
 * reference that is a known deal links as a deal whatever type it was stored under (older rows
 * stored a deal reference as OBLIGOR); a facility opens Disbursement on that facility.
 */
export function SubjectRef({ type, id }: { type?: string | null; id?: string | null }) {
  const { deals } = useDeals();
  if (!id) return <span className="muted">—</span>;
  const isDeal = deals.some((d) => d.reference === id);
  const norm = String(type ?? "").replace(/([a-z])([A-Z])/g, "$1_$2").toUpperCase();
  const label = subjectTypeLabel(type);
  let link: ReactNode;
  if (isDeal && norm !== "EXPOSURE") link = <SubjectLink type="Application" id={id} />;
  else if (norm === "EXPOSURE") link = <SubjectLink type="Exposure" id={id} />;
  else if (norm === "OBLIGOR" || norm === "COUNTERPARTY") link = <SubjectLink type="Counterparty" id={id} />;
  else if (norm === "FACILITY") {
    link = (
      <NavLink to="disbursement" opts={{ focus: `facility:${id}` }} title="Open the facility on Disbursement & CPs">
        <span className="ref">{id}</span>
      </NavLink>
    );
  } else link = <span className="ref">{id}</span>;
  return <span className="nowrap">{label ? <span className="small muted">{isDeal && norm !== "EXPOSURE" ? "Deal" : label} </span> : null}{link}</span>;
}
