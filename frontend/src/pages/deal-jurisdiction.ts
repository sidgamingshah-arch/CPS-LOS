/**
 * Theme T (T1c): the jurisdiction of the deal a facility form belongs to, so its FACILITY_TYPE picker offers the values
 * scoped to that jurisdiction (an Islamic type only where the bank enabled it). The reference is the form's own, else
 * the deal the route holds (an edit opened from a facility row). Undefined until read, or when it cannot be read: the
 * picker then offers the unscoped values only, which is the shipped list.
 */
import { useEffect, useState } from "react";
import { origination } from "../api";
import { parseHash } from "../app-context";

const known = new Map<string, string | undefined>();

export function useDealJurisdiction(reference?: string): string | undefined {
  const ref = reference || (typeof window !== "undefined" ? parseHash(window.location.hash)?.ref : undefined);
  const [jur, setJur] = useState<string | undefined>(() => (ref ? known.get(ref) : undefined));
  useEffect(() => {
    if (!ref) { setJur(undefined); return; }
    if (known.has(ref)) { setJur(known.get(ref)); return; }
    let alive = true;
    origination.get(ref)
      .then((a: any) => {
        const j = typeof a?.jurisdiction === "string" && a.jurisdiction ? a.jurisdiction : undefined;
        known.set(ref, j);
        if (alive) setJur(j);
      })
      .catch(() => { if (alive) setJur(undefined); });
    return () => { alive = false; };
  }, [ref]);
  return jur;
}
