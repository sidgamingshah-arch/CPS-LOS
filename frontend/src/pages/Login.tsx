import { useEffect, useRef, useState } from "react";
import { setBranding, useBranding } from "../branding";
import { auth, security, setAuthToken, type LoginResult, type SecurityMode } from "../api";
import { beginOidcLogin, completeOidcLogin, isOidcCallback } from "../oidc";
import { takeLogoutNote } from "../session";
import { qk, queryClient } from "../query";
import { ACTORS } from "../app-context";
import { Button, Field, Select } from "../ui";
import SetPasswordDialog from "../SetPasswordDialog";

const DEMO_PASSWORD = "Helix@2026";

/**
 * Login screen — the front door. Its behaviour is driven by the platform's
 * `helix.security.mode` (fetched unauthenticated from `/config/api/security/mode`):
 *
 *  - `none` (DEFAULT): the demo login — the RBAC personas (one per actor, shared demo password)
 *    authenticate against config-service, which mints the HMAC bearer token the gateway verifies
 *    and injects as X-Actor.
 *  - `oidc`: the persona form is replaced by a single "Sign in with SSO" action that runs an
 *    Authorization-Code + PKCE redirect to the IdP; the returned JWT is stored via setAuthToken
 *    and thereafter sent as `Authorization: Bearer` on every request. The verified token's
 *    username + roles (read back from `/config/api/security/whoami`) become the identity.
 *
 * One submit path: the form's onSubmit (a click on the submit Button and Enter both land there,
 * once); an in-flight guard stops a double submit.
 *
 * Layout reuses the external-surface classes (.portal-head brand block, .portal-card) because no
 * .auth-* classes exist yet; the two inline styles are page geometry only (a foundation follow-up
 * asks for .auth-shell / .auth-card so they can go).
 */
export default function Login({ onLogin, embedded, actorHint }: {
  onLogin: (token: string, actor: string, displayName: string, roles: string[]) => void;
  /** Rendered inside the sign-in-again dialog (ENG-06): the form only, no full-page shell, no logout note. */
  embedded?: boolean;
  /** The identity to preselect (the person whose session the gateway refused). */
  actorHint?: string;
}) {
  const [username, setUsername] = useState(actorHint || "demo.user");
  const [password, setPassword] = useState(DEMO_PASSWORD);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [mode, setMode] = useState<SecurityMode | null>(null);
  const inFlight = useRef(false);
  const [typedUser, setTypedUser] = useState(false);
  const [firstSignIn, setFirstSignIn] = useState<{ result: LoginResult; typed: string } | null>(null);
  const brand = useBranding();
  // A logout the server could not record (SEC-05): one quiet line, once. The tab forgot its token either way.
  const [logoutNote] = useState<string | null>(() => (embedded ? null : takeLogoutNote()));

  // Resolve the security mode, and — if we've landed back from an IdP redirect — finish the
  // OIDC exchange automatically.
  useEffect(() => {
    let cancelled = false;
    // A keyed query (query.ts): the mode is read once and shared with every other reader.
    queryClient.fetchQuery({ queryKey: qk.securityMode(), queryFn: () => security.mode(), staleTime: 5 * 60_000 })
      .then(async (m) => {
        if (cancelled) return;
        setMode(m);
        setBranding(m.branding ?? null);   // Theme N: the sign-in page wears the active branding (none = the shipped look)
        if (m.oidc && isOidcCallback()) {
          setBusy(true);
          try {
            const token = await completeOidcLogin(m);
            setAuthToken(token);
            const me = await security.whoami();
            onLogin(token, me.actor, me.actor, me.roles || []);
          } catch (e: any) {
            if (!cancelled) setErr(e.message || "SSO sign-in failed");
          } finally {
            if (!cancelled) setBusy(false);
          }
        }
      })
      // The mode read is unauthenticated; when config-service cannot answer, the demo form is the
      // only safe front door (the gateway still verifies every token it is shown).
      .catch(() => { if (!cancelled) setMode({ mode: "none", oidc: false, ldap: false, secured: false }); });
    return () => { cancelled = true; };
  }, [onLogin]);

  async function submitPassword() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setErr(null);
    try {
      const r = await auth.login(username.trim(), password);
      // U4 lane d: an initial credential — the person sets their own password before the app opens.
      if (r.passwordChangeRequired) { setFirstSignIn({ result: r, typed: password }); return; }
      onLogin(r.token, r.actor, r.displayName, r.roles);
    } catch (e: any) {
      setErr(e.message || "Login failed");
    } finally { setBusy(false); inFlight.current = false; }
  }

  async function submitSso() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setErr(null);
    try {
      if (mode) await beginOidcLogin(mode);
    } catch (e: any) {
      setErr(e.message || "SSO sign-in failed");
      setBusy(false);
      inFlight.current = false;
    }
  }

  const oidc = mode?.oidc === true;
  const actorOptions = ACTORS.includes(username) ? ACTORS : [username, ...ACTORS];

  const card = oidc ? (
    <>
      <h3>{embedded ? "Sign in again" : "Sign in"}</h3>
      <p className="portal-lede">
        Single sign-on is enabled. You&apos;ll be redirected to your identity provider; your verified
        identity and roles drive every action and every segregation-of-duties check.
      </p>
      {err && <div className="alert err" role="alert">{err}</div>}
      <Button busy={busy} onClick={submitSso}>Sign in with SSO</Button>
    </>
  ) : (
    <form onSubmit={(e) => { e.preventDefault(); submitPassword(); }}>
      {!embedded && <h3>Sign in</h3>}
      <Field label="User">
        {typedUser ? (
          <input type="text" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username"
            aria-label="User name" data-typed-user />
        ) : (
          <Select value={username} onChange={setUsername} options={actorOptions.map((a) => ({ code: a, label: a }))} />
        )}
      </Field>
      <Field label="Password">
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoFocus
          autoComplete="current-password" />
      </Field>
      {err && <div className="alert err" role="alert">{err}</div>}
      <div className="mt-12">
        <Button type="submit" busy={busy}>Sign in</Button>
      </div>
      {!typedUser && (
        // U4 lane d: a person added through User Administration is not in the persona list; they type their name.
        // (The label avoids the words of the submit button, which the browser suites click by its text.)
        <div className="mt-8" data-another-user>
          <Button kind="subtle" onClick={() => { setTypedUser(true); setUsername(""); setPassword(""); }}>
            Use another user name
          </Button>
        </div>
      )}
      {!embedded && (
        <p className="portal-lede mt-16 mb-0 small">
          Demo personas map to RBAC roles. Shared demo password: <span className="mono">{DEMO_PASSWORD}</span>.
          Your verified login is the identity every write and every segregation-of-duties check uses.
        </p>
      )}
    </form>
  );
  // U4 lane d: the set-password dialog sits OUTSIDE the sign-in form, so its own submit never reaches the form's.
  const firstSignInDialog = firstSignIn && (
    <SetPasswordDialog initial={firstSignIn.result} currentPassword={firstSignIn.typed}
      onCancel={() => { setFirstSignIn(null); setErr("Your password was not set, so you are not signed in."); }}
      onDone={(fresh) => { setFirstSignIn(null); onLogin(fresh.token, fresh.actor, fresh.displayName, fresh.roles); }} />
  );
  if (embedded) return <div className="stack" data-sign-in-again>{card}{firstSignInDialog}</div>;

  return (
    // ui-contract: allow inline-style — page geometry (full-height centring + 16px gutter); no .auth-shell class exists yet
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: "24px 16px" }}>
      {/* ui-contract: allow inline-style — the sign-in column's fluid width cap; no .auth-card class exists yet */}
      <div className="stack w-100" style={{ maxWidth: 420 }}>
        <div className="portal-head">
          {brand ? (
            <div className="portal-brand" data-branded="true">
              {brand.logo && <img className="brand-logo-img" src={brand.logo.dataUri} alt={brand.logo.alt} />}
              {brand.productName}
            </div>
          ) : (
          <div className="portal-brand">Heli<span>x</span></div>
          )}
        </div>

        <div className="portal-card">
          {logoutNote && <p className="portal-lede small" role="status" data-logout-note>{logoutNote}</p>}
          {card}
          {firstSignInDialog}
        </div>
      </div>
    </div>
  );
}
