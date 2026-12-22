/**
 * Counterparty portal — the external-facing RFI surface.
 *
 * An external counterparty opens a one-time link (#/portal?token=… or the legacy ?token=). The
 * EXTERNAL shell (App) parses the token and renders <Portal external token=…/>: no Login, sidebar,
 * topbar, copilot dock or internal identity. The token is the ONLY credential — portal.* calls send
 * neither Authorization nor X-Actor — so this page never names an internal actor either. The
 * counterparty reads the Request-for-Information (topic, question, message timeline), types a
 * response, and uploads supporting documents. An invalid / expired token is a clean message.
 *
 * Reached INSIDE the internal shell (no token), the page explains that RFIs are answered by the
 * counterparty through their own link, and points to the internal query threads on My Workspace.
 */
import { useCallback, useEffect, useState } from "react";
import { portal, type PortalCaptcha, type PortalContext, fmt } from "../api";
import {
  Button, Card, EmptyState, MultiFileInput, NavLink, PageHeader, StatusChip, type Tone, useAction,
} from "../ui";

const PORTAL_TONE: Record<string, Tone | undefined> = { RESPONDED: "info", RESOLVED: "ok" };

export default function Portal({ external, token: tokenProp }: { external?: boolean; token?: string }) {
  if (!external) return <InternalPortalRoute />;
  return <ExternalPortal initialToken={tokenProp ?? ""} />;
}

/** The internal route: never a token box inside the operator shell. */
function InternalPortalRoute() {
  return (
    <div className="stack">
      <PageHeader lanes={[]} />
      <Card>
        <EmptyState glyph="✉"
          title="RFIs are answered by the counterparty, through their own link"
          sub="Raising an external RFI mints a one-time link for the counterparty. They open it without signing in; their reply lands on the query thread. Internal teams follow those threads from My Workspace."
          action={<NavLink to="home" kind="button">Open my queries on My Workspace →</NavLink>} />
      </Card>
    </div>
  );
}

function ExternalPortal({ initialToken }: { initialToken: string }) {
  const { run, busy } = useAction();
  const [tokenInput, setTokenInput] = useState<string>(initialToken);
  const [token, setToken] = useState<string | null>(null);
  const [ctx, setCtx] = useState<PortalContext | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [reply, setReply] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  // Theme R: the check question, only when the bank turned a CAPTCHA provider on (none as shipped).
  const [captcha, setCaptcha] = useState<PortalCaptcha | null>(null);
  const [captchaAnswer, setCaptchaAnswer] = useState("");
  const refreshCaptcha = useCallback(async (t: string) => {
    setCaptchaAnswer("");
    try { setCaptcha(await portal.captcha(t)); } catch { setCaptcha(null); }
  }, []);
  /** One answer per write: the built-in challenge is single-use, so a fresh one is fetched after each send. */
  const captchaToken = () => (captcha?.required && captcha.challengeId)
    ? `${captcha.challengeId}:${captchaAnswer.trim()}` : undefined;
  const needsAnswer = !!captcha?.required && !captchaAnswer.trim();

  const load = useCallback(async (t: string) => {
    const tok = t.trim();
    if (!tok) return;
    setLoading(true);
    setError(null);
    try {
      const c = await portal.context(tok);
      setCtx(c);
      setToken(tok);
      refreshCaptcha(tok);
    } catch (e: any) {
      setCtx(null);
      setToken(null);
      setError(e?.message || "This link is invalid or has expired. Check the link in your invitation email or contact your relationship manager.");
    } finally {
      setLoading(false);
    }
  }, [refreshCaptcha]);

  // The external shell hands the token in; open it straight away.
  useEffect(() => { if (initialToken) load(initialToken); }, [initialToken, load]);

  const sendReply = () => run(async () => {
    if (!token) return null;
    try {
      const c = await portal.respond(token, reply.trim(), undefined, captchaToken());
      setCtx(c);
      setReply("");
      return c;
    } finally {
      if (captcha?.required) await refreshCaptcha(token);
    }
  }, { success: "Response submitted" });

  const doUpload = () => run(async () => {
    if (!token || files.length === 0) return [];
    const names: string[] = [];
    if (captcha?.required) {
      // each file is one write with its own single-use answer: send the first, keep the rest for the next answer
      const [first, ...rest] = files;
      try {
        const r = await portal.upload(token, first, undefined, captchaToken());
        names.push(r.fileName ?? first.name);
        setFiles(rest);
      } catch (e) {
        await refreshCaptcha(token);   // the answer is spent either way; on success load() below issues the next one
        throw e;
      }
    } else {
      for (const f of files) {
        const r = await portal.upload(token, f);
        names.push(r.fileName ?? f.name);
      }
      setFiles([]);
    }
    await load(token);   // refresh the timeline so a logged upload shows
    return names;
  }, { success: (names) => `Uploaded ${(names ?? []).join(", ")}` });

  const reset = () => { setToken(null); setCtx(null); setError(null); setReply(""); setFiles([]); };

  return (
    <div className="portal-shell">
      <header className="portal-head">
        <div className="portal-brand">Heli<span>x</span> · Counterparty portal</div>
        <div className="portal-tag">Requests for information from your bank · secured by your one-time link</div>
      </header>

      {!ctx && (
        <section className="portal-card portal-gate">
          <h3>Open your request</h3>
          <p className="portal-lede">
            {loading ? "Opening your request…" : "Paste the secure token from your invitation email to view the request and respond."}
          </p>
          <div className="portal-token-row">
            <input
              className="portal-token-input"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              placeholder="Paste your access token"
              aria-label="Access token"
              onKeyDown={(e) => { if (e.key === "Enter") load(tokenInput); }}
            />
            <Button onClick={() => load(tokenInput)} busy={loading} disabled={!tokenInput.trim()}>Open</Button>
          </div>
          {error && <div className="alert err portal-error" role="alert">{error}</div>}
        </section>
      )}

      {ctx && (
        <>
          <section className="portal-card">
            <div className="portal-req-head">
              <div>
                <div className="portal-topic-label">Request topic</div>
                <h3 className="portal-topic">{ctx.topic}</h3>
              </div>
              <div className="portal-meta">
                {/* tone: query-thread statuses outside the contract table — RESPONDED means the bank
                    has the counterparty's reply (info), RESOLVED is closed (ok); the rest use statusTone */}
                <StatusChip status={ctx.status} tone={PORTAL_TONE[String(ctx.status ?? "").toUpperCase()]} />
                {ctx.deadline && <span className="portal-deadline">Due {fmt.date(ctx.deadline)}</span>}
              </div>
            </div>
            <div className="portal-question">{ctx.question}</div>
            <Button kind="ghost" size="sm" onClick={reset}>← Open a different request</Button>
          </section>

          <section className="portal-card">
            <h4 className="portal-section-title">Conversation</h4>
            {(ctx.messages ?? []).length === 0 ? (
              <div className="muted">No messages yet — your response will start the thread.</div>
            ) : (
              <ul className="portal-timeline">
                {ctx.messages.map((m, i) => (
                  <li key={i} className="portal-msg">
                    <div className="portal-msg-head">
                      <span className="portal-msg-author">{m.author}</span>
                      <span className="portal-msg-at">{fmt.dateTime(m.at)}</span>
                    </div>
                    {/* Message bodies are data: plain text, never HTML, never live links. */}
                    <div className="portal-msg-body">{m.body}</div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="portal-card">
            <h4 className="portal-section-title">Your response</h4>
            <textarea
              className="portal-reply"
              rows={4}
              value={reply}
              onChange={(e) => setReply(e.target.value)}
              placeholder="Type your response…"
              aria-label="Your response"
            />
            <div className="row mt-8">
              <Button onClick={sendReply} busy={busy} disabled={!reply.trim() || needsAnswer}>Submit response</Button>
            </div>
          </section>

          <section className="portal-card">
            <h4 className="portal-section-title">Upload documents</h4>
            <p className="portal-lede">Attach supporting documents (PDF, image or office files).</p>
            <MultiFileInput files={files} onChange={setFiles} ariaLabel="Choose documents to upload"
              buttonLabel="Choose documents" disabled={busy} />
            <div className="row mt-8">
              <Button onClick={doUpload} busy={busy} disabled={files.length === 0 || needsAnswer}>Upload</Button>
            </div>
            {captcha?.required && files.length > 1 && (
              <p className="portal-lede">Each file is sent with its own check answer: the first file goes now, then answer the next question for the rest.</p>
            )}
          </section>

          {captcha?.required && (
            <section className="portal-card" data-portal-captcha>
              <h4 className="portal-section-title">Check question</h4>
              <p className="portal-lede">Answer this before you send a response or a document. {captcha.question}</p>
              <input className="portal-token-input" value={captchaAnswer} inputMode="numeric"
                onChange={(e) => setCaptchaAnswer(e.target.value)} aria-label="Answer to the check question" />
            </section>
          )}
        </>
      )}

      <div className="portal-foot">
        Secured by Helix · Do not share your access token — it is the only key to this request.
      </div>
    </div>
  );
}
