/**
 * Shared helpers for the counterparty-onboarding screens (Counterparties, its External ratings and
 * Lifecycle tabs, In-Principle Notes). Imported only by those pages.
 */
import { useMemo } from "react";
import { config, masters } from "../api";
import { type SelectOption, useAsync } from "../ui";

/**
 * The jurisdictions offered at onboarding: every profile config.jurisdictions() lists, less those whose ACTIVE
 * JURISDICTION_AVAILABILITY record (a governed, maker-checker master, one global record per profile) says
 * `onboarding: false`. A profile with no record is offered. Both reads must succeed: while either fails the hook
 * reports its error and offers nothing, never a guessed list.
 */
export function useOnboardingJurisdictions(): {
  options: SelectOption[]; codes: string[]; loading: boolean; error: string | null; reload: () => void;
} {
  const q = useAsync<[any[], any[]]>(
    () => Promise.all([config.jurisdictions(), masters.list("JURISDICTION_AVAILABILITY")]), []);
  const options = useMemo<SelectOption[]>(() => {
    if (!q.data) return [];
    const [profiles, availability] = q.data; // masters.list reads the ACTIVE records only
    const hidden = new Set((availability ?? [])
      .filter((r: any) => r?.payload?.onboarding === false)
      .map((r: any) => String(r.recordKey)));
    return (profiles ?? [])
      .filter((j: any) => j?.code && !hidden.has(String(j.code)))
      .map((j: any) => ({ code: String(j.code), label: String(j.code) }));
  }, [q.data]);
  return { options: q.error ? [] : options, codes: q.error ? [] : options.map((o) => o.code), loading: q.loading,
    error: q.error, reload: q.reload };
}

/** A role that marks a relationship manager: RM, RM_HEAD, …_RM. */
export function isRmRole(role: string): boolean {
  return /^RM(_|$)|_RM$/i.test(role);
}

/**
 * The RM directory, read from the ACTOR_ROLE master (users granted an RM role). No seeded names
 * are invented when it cannot be read — the caller renders the failure.
 */
export function useRmDirectory(): { rms: string[]; loading: boolean; error: string | null } {
  const q = useAsync<any[]>(() => masters.list("ACTOR_ROLE"), []);
  const rms = useMemo(() => Array.from(new Set((q.data ?? [])
    .filter((r: any) => {
      const p = r?.payload || {};
      const roles: string[] = Array.isArray(p.roles) ? p.roles.map(String) : (p.role ? [String(p.role)] : []);
      return roles.some(isRmRole);
    })
    .map((r: any) => String(r.recordKey ?? ""))
    .filter(Boolean))).sort(), [q.data]);
  return { rms, loading: q.loading, error: q.error };
}

/** Byte size for a stored document row. */
export function sizeLabel(n?: number | null): string {
  if (n == null) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}
