/**
 * Step-up (Theme R): an act the governed LOGIN_POLICY lists (`stepUp.actions`) needs a recent re-authentication, and
 * the service refuses it 403 `STEP_UP_REQUIRED: …` until it has one. This dialog is how a person gives it:
 *
 *  - api.ts `call()` / `postForm()` hand the refusal to the handler this host registers (one dialog, however many
 *    requests were refused at once);
 *  - built-in sign-in (security mode `none`): the person re-enters their password; `auth.stepUp` sends it ONCE in the
 *    request body to `POST /config/api/auth/step-up` with this tab's bearer, and session.ts swaps this tab's token for
 *    the re-authenticated one (memory + this tab's sessionStorage, never localStorage). The field is emptied the
 *    moment it is sent and the password is kept nowhere — not in state, storage or a log. The refused request is then
 *    sent again once;
 *  - a bank identity provider (oidc / ldap): Helix never takes that password, and this screen cannot yet ask the
 *    provider for a fresh, strong sign-in (oidc.ts sends no max_age / prompt / acr_values; under ldap step-up has no
 *    path at all). So the dialog states that limit — not a remedy it cannot deliver — and offers only Cancel;
 *  - Cancel (or Escape) leaves the original refusal to the caller, unchanged; a failed step-up shows the server's own
 *    sentence and the person may try again or cancel.
 *
 * Mounted once by the internal shell (App), beside ConfirmHost; never in the counterparty portal, whose calls carry
 * no session.
 */
import { useEffect, useRef, useState } from "react";
import { auth, registerStepUpHandler, type SecurityMode } from "./api";
import { useSecurityMode } from "./query";
import { stepUpReason } from "./session";
import { Button, Field, Modal, Notice } from "./ui";

type StepUpRequest = { id: number; refusal: string; resolve: (ok: boolean) => void };

/** How this tab signed in: a bank identity provider (oidc / ldap), Helix's built-in sign-in, or not read yet. */
export function signInKind(mode: SecurityMode | undefined, pending: boolean): "builtin" | "idp" | "checking" {
  if (mode) {
    const m = String(mode.mode ?? "").toLowerCase();
    return mode.oidc === true || mode.ldap === true || m === "oidc" || m === "ldap" ? "idp" : "builtin";
  }
  // Unreadable (config-service down): the built-in form, as on the Login screen — the server still decides.
  return pending ? "checking" : "builtin";
}

/** Mounted ONCE by the shell: registers the step-up handler and renders the dialog while a refusal waits on it. */
export function StepUpHost() {
  const [req, setReq] = useState<StepUpRequest | null>(null);
  const current = useRef<StepUpRequest | null>(null);
  current.current = req;
  useEffect(() => {
    let seq = 0;
    const off = registerStepUpHandler((refusal) => new Promise<boolean>((resolve) => {
      setReq({ id: ++seq, refusal, resolve });
    }));
    return () => {
      off();
      // Unmounted with a refusal waiting: the act is not retried; its caller shows the refusal.
      current.current?.resolve(false);
      current.current = null;
    };
  }, []);
  if (!req) return null;
  const done = (ok: boolean) => {
    current.current = null;
    setReq(null);
    req.resolve(ok);
  };
  return <StepUpDialog key={req.id} refusal={req.refusal} onDone={done} />;
}

function StepUpDialog({ refusal, onDone }: { refusal: string; onDone: (ok: boolean) => void }) {
  const mode = useSecurityMode();
  const kind = signInKind(mode.data, mode.isPending);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const settled = useRef(false);
  const field = useRef<HTMLInputElement>(null);
  // The field appears once the sign-in kind is read, and is disabled while a password is checked: focus it whenever it
  // is ready for typing (opened, read, or after a refusal).
  useEffect(() => { if (kind === "builtin" && !busy) field.current?.focus({ preventScroll: true }); }, [kind, busy]);
  const finish = (ok: boolean) => {
    if (settled.current) return;
    settled.current = true;
    setPassword("");
    onDone(ok);
  };

  const submit = async () => {
    if (busy || !password || kind !== "builtin") return;
    const pw = password;
    setPassword("");   // emptied at once: the password lives only in this one request
    setBusy(true);
    setErr(null);
    try {
      const out = await auth.stepUp(pw);
      if (out.ok) { finish(true); return; }
      setErr(out.message);
    } catch (e: any) {
      setErr(String(e?.message || "The password could not be confirmed. Try again."));
    } finally {
      if (!settled.current) setBusy(false);
    }
  };

  return (
    <Modal title="Confirm it is you" busy={busy} onClose={() => finish(false)}
      sub={kind === "idp"
        ? "This act is refused until a recent strong sign-in is confirmed."
        : "This act is refused until you confirm your sign-in; once you do, it is sent again once."}
      footer={<>
        <Button kind="subtle" disabled={busy} onClick={() => finish(false)}>Cancel</Button>
        {kind === "builtin" && (
          <Button busy={busy} disabled={!password} onClick={() => { void submit(); }}>Confirm and retry</Button>
        )}
      </>}>
      <div className="stack" data-step-up={kind}>
        <Notice kind="info" title="Why you are asked">
          <span data-step-up-reason>{stepUpReason(refusal)}</span>
        </Notice>
        {kind === "checking" && <p className="muted">Checking how this tab signed in…</p>}
        {kind === "idp" && (
          <p className="ask-body" data-step-up-idp>
            This act needs a recent strong sign-in from your bank&apos;s identity provider, which this screen cannot
            request yet. Cancel leaves the act as it was; ask your access administrator.
          </p>
        )}
        {kind === "builtin" && (
          <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
            <Field label="Password" hint="Your sign-in password, sent once to confirm it is you and not kept.">
              <input ref={field} type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password" disabled={busy} data-step-up-password />
            </Field>
          </form>
        )}
        {err && (
          <Notice kind="err" title="Not confirmed">
            <span data-step-up-error>{err}</span>
          </Notice>
        )}
      </div>
    </Modal>
  );
}
