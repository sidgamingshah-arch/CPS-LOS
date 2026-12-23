/**
 * Org hierarchy I (U1): the branch picker of the new-deal and onboarding forms. It offers the ACTIVE org units at level
 * BRANCH (ORG_UNIT, switched on), labelled with their name and the parent unit, and an explicit "None stated". The
 * level's own name comes from ORG_STRUCTURE/DEFAULT and passes through `term()`, so a bank renames it with
 * NOMENCLATURE. The server checks the code again on create (400 for anything but an active branch). Nothing routes,
 * pools, lists or scopes on a branch yet.
 */
import React from "react";
import { useQuery } from "@tanstack/react-query";
import { orgUnits } from "./api";
import { DegradedNotice, EntityPicker, type EntityPickerItem } from "./ui";
import { term } from "./nomenclature";

export const BRANCH_LEVEL = "BRANCH";
const NONE = "__none__";

/** The BRANCH level's label from the org structure (else "Branch"), as authored: a label point (`Field`) applies
 *  `term()` to it, so it is not applied twice here. */
export function useBranchLabel(): string {
  // ui-contract: allow optional-read — the level's authored label; without it the field reads "Branch"
  const s = useQuery({ queryKey: ["org", "structure"], queryFn: () => orgUnits.structure().catch(() => null), staleTime: 60_000 });
  const levels: any[] = Array.isArray(s.data?.payload?.levels) ? s.data.payload.levels : [];
  const lvl = levels.find((l) => l?.code === BRANCH_LEVEL);
  return typeof lvl?.label === "string" && lvl.label ? lvl.label : "Branch";
}

export function BranchPicker({ value, onChange, ariaLabel }: {
  value: string; onChange: (code: string) => void; ariaLabel?: string;
}) {
  const q = useQuery({ queryKey: ["org", "units"], queryFn: () => orgUnits.units(), staleTime: 60_000 });
  const rows: any[] = Array.isArray(q.data) ? q.data : [];
  // One line per code, the default (no-jurisdiction) line winning, as the server resolves a code.
  const byCode = new Map<string, any>();
  for (const u of rows) {
    const k = String(u?.recordKey ?? "");
    if (k && (u?.jurisdiction == null || !byCode.has(k))) byCode.set(k, u);
  }
  const units = [...byCode.values()];
  const names = new Map(units.map((u) => [String(u.recordKey), String(u?.payload?.name ?? u.recordKey)]));
  const items: EntityPickerItem[] = [{ id: NONE, label: term("None stated") }];
  for (const u of units) {
    const p = u?.payload ?? {};
    if (p.level !== BRANCH_LEVEL || p.active !== true) continue;
    const parent = p.parent ? names.get(String(p.parent)) ?? String(p.parent) : undefined;
    items.push({ id: String(u.recordKey), label: String(p.name ?? u.recordKey), sublabel: parent, meta: String(u.recordKey) });
  }
  // A code the form holds that is no longer offered (retired meanwhile) is shown as such, never as "None stated";
  // the server refuses it on create.
  if (value && q.isSuccess && !items.some((it) => it.id === value)) {
    items.push({ id: value, label: value, sublabel: term("No longer an active branch"), meta: value });
  }
  return (<>
    <EntityPicker items={items} value={value ? value : NONE} loading={q.isLoading} ariaLabel={ariaLabel}
      placeholder={term("None stated")} onChange={(id) => onChange(id === NONE ? "" : id)} />
    {q.isError && <DegradedNotice source="Org units" error={String((q.error as any)?.message ?? q.error)}>no branch can be picked; the record is created
      without one</DegradedNotice>}
  </>);
}
