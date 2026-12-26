/**
 * U3a — the bank's own application page (#/portal/apply), the first-party channel PORTAL.
 *
 * Rendered by App's external PortalApplicationShell: no sign-in, sidebar, top bar or internal identity. Every call is
 * anonymous (portalApplication.*: no Authorization, no X-Actor). The applicant's TRACKING CODE is the only credential:
 * 32 random bytes drawn here with crypto.getRandomValues at the first send, base64url (43 characters), kept in
 * component state only with the frozen body it was sent with, and sent ONLY in request bodies — never in the URL, the
 * hash, localStorage or sessionStorage. A retry resends the same code and body (the server's idempotent replay);
 * editing the form after a refusal starts a new code. The receipt shows the code ONCE, with a copy button.
 *
 * The page shows statuses only (the server's applicant view); a refusal is its own sentence. A closed page shows the
 * refusal and no form. The server's caps stand; the page checks them first so an oversize file is never sent.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  portalApplication, type PortalApplicationForm, type PortalApplicationView, type PortalCaptcha,
} from "../api";
import {
  Button, Card, Field, MultiFileInput, PageHeader, RefusalNotice, Select, StatusChip, Tabs, humanizeKey, useAction,
} from "../ui";
import { term } from "../nomenclature";

type Mode = "apply" | "check";

/** A refusal's sentence for the applicant: the server's own words, without its leading code. */
export function sentence(e: unknown, fallback = "The request could not be completed. Try again."): string {
  const m = String((e as { message?: unknown })?.message ?? "").trim();
  const s = m.replace(/^[A-Z][A-Z0-9_]*:\s*/, "").trim();
  return s || fallback;
}

/** A fresh 256-bit tracking code, base64url without padding (43 characters). */
export function drawTrackingCode(): string {
  const b = new Uint8Array(32);
  crypto.getRandomValues(b);
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fileToBase64(f: File): Promise<string> {
  return f.arrayBuffer().then((buf) => {
    const bytes = new Uint8Array(buf);
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    return btoa(s);
  });
}

const EMPTY = {
  legalName: "", legalForm: "", registrationNo: "", pan: "", gstin: "", lei: "", cin: "", jurisdiction: "",
  segment: "", sector: "", country: "",
  facilityType: "", requestedAmount: "", currency: "", tenorMonths: "", purpose: "", collateralType: "",
  collateralValue: "", secured: false,
};
type Draft = typeof EMPTY;

export default function PortalApplication() {
  const [mode, setMode] = useState<Mode>("apply");
  const [form, setForm] = useState<PortalApplicationForm | null>(null);
  const [closed, setClosed] = useState<string | null>(null);
  const [readSeq, setReadSeq] = useState(0);
  useEffect(() => {
    setClosed(null);
    portalApplication.form().then(setForm).catch((e: any) =>
      setClosed(sentence(e, "Applications through this page are not open")));
  }, [readSeq]);
  return (
    <div className="stack" data-portal-application>
      <PageHeader lanes={[]} title="Apply for business credit"
        purpose="Send your company's application and its documents to the bank, then check its progress with your tracking code." />
      <Tabs tabs={[{ key: "apply", label: "Apply" }, { key: "check", label: "Check an application" }]}
        active={mode} onChange={(k) => setMode(k as Mode)} />
      {/* Both modes stay mounted, so a receipt (and the code shown once) survives a switch to the other tab. */}
      <div hidden={mode !== "apply"}>
        {closed
          ? <Card>
              <RefusalNotice message={closed} />
              <div className="row mt-8"><Button kind="ghost" size="sm" onClick={() => setReadSeq((n) => n + 1)}>Try again</Button></div>
            </Card>
          : form ? <ApplyForm form={form} /> : <Card><p className="muted">Opening the application form…</p></Card>}
      </div>
      <div hidden={mode !== "check"} data-check-mode>
        <CheckApplication form={form} />
      </div>
    </div>
  );
}

function ApplyForm({ form }: { form: PortalApplicationForm }) {
  const { run, busy } = useAction();
  const [refusal, setRefusal] = useState<string | null>(null);
  const clearRefusal = () => setRefusal(null);
  const [d, setD] = useState<Draft>(EMPTY);
  const [files, setFiles] = useState<File[]>([]);
  const [types, setTypes] = useState<Record<string, string>>({});
  const [fileError, setFileError] = useState<string | null>(null);
  const [captcha, setCaptcha] = useState<PortalCaptcha | null>(null);
  const [answer, setAnswer] = useState("");
  const [receipt, setReceipt] = useState<{ code: string; view: PortalApplicationView } | null>(null);
  // The code and the frozen body it was first sent with: a retry resends both; an edit drops them.
  const pending = useRef<{ code: string; body: Record<string, unknown> } | null>(null);

  // Every edit moves the generation: work started before it (an encoding, a check-question read) is discarded.
  const gen = useRef(0);
  const edit = (k: keyof Draft, v: string | boolean) => {
    gen.current++;
    pending.current = null; setCaptcha(null); setAnswer(""); clearRefusal();
    setD((x) => ({ ...x, [k]: v }));
  };
  const pickFiles = (fs: File[]) => {
    gen.current++;
    pending.current = null; setCaptcha(null); setAnswer(""); clearRefusal();
    if (fs.length > form.maxDocuments) {
      setFileError(`At most ${form.maxDocuments} documents can be sent with one application.`);
      return;
    }
    const big = fs.find((f) => f.size > form.maxDocumentBytes);
    if (big) {
      setFileError(`${big.name} is larger than ${Math.floor(form.maxDocumentBytes / 1024)} KB, the most this page takes.`);
      return;
    }
    setFileError(null);
    setFiles(fs);
  };

  const buildBody = async (code: string) => {
    const txt = (s: string) => (s.trim() ? s.trim() : undefined);
    const num = (s: string) => (s.trim() ? Number(s) : undefined);
    const docs = [];
    for (const f of files) {
      docs.push({ fileName: f.name, declaredType: types[f.name] || "", contentType: f.type || "application/octet-stream",
        contentBase64: await fileToBase64(f) });
    }
    return {
      token: code,
      customer: {
        legalName: txt(d.legalName), legalForm: txt(d.legalForm), registrationNo: txt(d.registrationNo), pan: txt(d.pan),
        gstin: txt(d.gstin), lei: txt(d.lei), cin: txt(d.cin), jurisdiction: txt(d.jurisdiction), segment: txt(d.segment),
        sector: txt(d.sector), country: txt(d.country),
      },
      application: {
        facilityType: txt(d.facilityType), requestedAmount: num(d.requestedAmount), currency: txt(d.currency),
        tenorMonths: num(d.tenorMonths), purpose: txt(d.purpose), collateralType: txt(d.collateralType),
        collateralValue: num(d.collateralValue), secured: d.secured,
      },
      documents: docs,
    };
  };

  /**
   * First click: draw the code and ask the check question. Second: send with the answer. A refusal is shown as its
   * sentence on the page; the code and frozen body stay for a retry (a new check question is asked for it).
   */
  const send = () => run(async () => {
    setRefusal(null);
    try {
      const g = gen.current;
      if (!pending.current) {
        const code = drawTrackingCode();
        const body = await buildBody(code);
        if (g !== gen.current) return null;            // edited while encoding: nothing is frozen
        pending.current = { code, body };
      }
      if (!captcha?.challengeId) {
        const c = await portalApplication.captcha(pending.current.code);
        if (g !== gen.current) return null;            // edited while asking: the question was for the old code
        setAnswer("");
        setCaptcha(c);
        return null;
      }
      const { code, body } = pending.current;
      const spent = `${captcha.challengeId}:${answer.trim()}`;
      setCaptcha(null);   // the answer is spent either way
      setAnswer("");
      const view = await portalApplication.submit(body, spent);
      setReceipt({ code, view });
      pending.current = null;
      return view;
    } catch (e) {
      setRefusal(sentence(e));
      return null;
    }
  });

  if (receipt) return <Receipt code={receipt.code} view={receipt.view} />;
  const listOrText = (k: keyof Draft, label: string, options: string[]) => (
    <Field label={label}>
      {options.length > 0
        ? <Select value={String(d[k])} onChange={(v) => edit(k, v)} placeholder="Choose…" ariaLabel={term(label)}
            options={options.map((o) => ({ code: o, label: humanizeKey(o) }))} />
        : <input value={String(d[k])} onChange={(e) => edit(k, e.target.value)} />}
    </Field>
  );
  const input = (k: keyof Draft, label: string, kind: "text" | "number" = "text") => (
    <Field label={label}>
      <input type={kind} value={String(d[k])} onChange={(e) => edit(k, e.target.value)} />
    </Field>
  );
  return (
    <>
      <Card title={term("Your company")}>
        <div className="grid-2">
          {input("legalName", "Legal name")}
          {input("legalForm", "Legal form")}
          {input("registrationNo", "Registration number")}
          {input("pan", "PAN")}
          {input("gstin", "GSTIN")}
          {input("cin", "CIN")}
          {input("lei", "LEI")}
          {listOrText("jurisdiction", "Jurisdiction", form.jurisdictions)}
          {listOrText("segment", "Segment", form.segments)}
          {input("sector", "Sector")}
          {input("country", "Country")}
        </div>
      </Card>
      <Card title={term("The credit you are asking for")}>
        <div className="grid-2">
          {form.facilityTypeEntry === "NONE_TAKEN"
            ? <Field label="Facility type"><p className="muted">{form.facilityTypeNote ?? "No facility type can be taken through this page"}</p></Field>
            : listOrText("facilityType", "Facility type", form.facilityTypes)}
          {input("requestedAmount", "Requested amount", "number")}
          {input("currency", "Currency")}
          {input("tenorMonths", "Tenor (months)", "number")}
          {input("purpose", "Purpose")}
          {input("collateralType", "Collateral type")}
          {input("collateralValue", "Collateral value", "number")}
          <Field label="Secured">
            <input type="checkbox" checked={d.secured} onChange={(e) => edit("secured", e.target.checked)} />
          </Field>
        </div>
      </Card>
      <Card title={term("Documents")}
        sub={`Required: ${form.requiredDocuments.map(humanizeKey).join(", ")}. At most ${form.maxDocuments} files.`}>
        <MultiFileInput files={files} onChange={pickFiles} ariaLabel="Documents" />
        {fileError && <RefusalNotice message={fileError} />}
        {files.map((f) => (
          <Field key={f.name} label={`Document type of ${f.name}`}>
            <Select value={types[f.name] ?? ""} placeholder="Choose…" autoSingle={false}
              ariaLabel={`Document type of ${f.name}`}
              options={form.requiredDocuments.map((t) => ({ code: t, label: humanizeKey(t) }))}
              onChange={(v) => { gen.current++; pending.current = null; setCaptcha(null); setTypes((t) => ({ ...t, [f.name]: v })); }} />
          </Field>
        ))}
      </Card>
      <Card title={term("Send")}>
        {captcha?.question && (
          <Field label="Check question" hint={captcha.question}>
            <input value={answer} onChange={(e) => setAnswer(e.target.value)} aria-label="Check answer" />
          </Field>
        )}
        {refusal && <RefusalNotice message={refusal} />}
        <div className="row mt-8">
          <Button onClick={send} busy={busy} disabled={!!captcha?.question && !answer.trim()}>
            {captcha?.question ? "Send application" : "Continue"}
          </Button>
        </div>
      </Card>
    </>
  );
}

function Receipt({ code, view }: { code: string; view: PortalApplicationView }) {
  const [shown, setShown] = useState(true);
  return (
    <Card title={term("Application received")}>
      <ViewBody view={view} />
      {shown && (
        <div data-tracking-code-panel>
          <Field label="Your tracking code" hint="Keep it: it is shown only once and is the only way to check this application here. It cannot be recovered.">
            <input readOnly value={code} aria-label="Your tracking code" data-tracking-code />
          </Field>
          <div className="row">
            <Button size="sm" kind="ghost" onClick={() => navigator.clipboard?.writeText(code)}>Copy</Button>
            <Button size="sm" kind="ghost" onClick={() => setShown(false)}>I have kept it</Button>
          </div>
        </div>
      )}
    </Card>
  );
}

function ViewBody({ view }: { view: PortalApplicationView }) {
  return (
    <div className="stack" data-applicant-view>
      <div className="row">
        <span>{term("Application reference")}: <strong>{view.applicationRef}</strong></span>
        <StatusChip status={view.status} label={humanizeKey(view.status)} />
      </div>
      {view.status === "INFORMATION_REQUIRED" && (
        <p data-documents-required>Still needed: {view.documentsRequired.map(humanizeKey).join(", ")}</p>
      )}
      <ul>
        {view.documents.map((doc, i) => (
          <li key={i}>{humanizeKey(doc.declaredType ?? "DOCUMENT")} <StatusChip status={doc.status} label={humanizeKey(doc.status)} /></li>
        ))}
      </ul>
    </div>
  );
}

function CheckApplication({ form }: { form: PortalApplicationForm | null }) {
  const { run, busy } = useAction();
  const [refusal, setRefusal] = useState<string | null>(null);
  const [code, setCode] = useState("");
  // The code a view was read with, in memory only while that view is shown (the upload needs it); never stored.
  const [viewCode, setViewCode] = useState<string | null>(null);
  const [view, setView] = useState<PortalApplicationView | null>(null);
  const check = () => run(async () => {
    setRefusal(null);
    setView(null);
    setViewCode(null);
    try {
      const c = code.trim();
      const v = await portalApplication.status(c);
      setView(v);
      setViewCode(c);
      setCode("");
      return v;
    } catch (e) {
      setRefusal(sentence(e));
      return null;
    }
  });
  const ready = useMemo(() => code.trim().length > 0, [code]);
  return (
    <Card title={term("Check an application")}>
      <Field label="Tracking code">
        <input value={code} onChange={(e) => setCode(e.target.value)} aria-label="Tracking code" autoComplete="off" />
      </Field>
      <div className="row mt-8"><Button onClick={check} busy={busy} disabled={!ready}>Check</Button></div>
      {refusal && <RefusalNotice message={refusal} />}
      {view && <ViewBody view={view} />}
      {view && viewCode && form && view.status === "INFORMATION_REQUIRED" && view.documentsRequired.length > 0 && (
        <MoreDocuments code={viewCode} view={view} form={form} onView={setView} />
      )}
    </Card>
  );
}

/** Tier 2: send a document still required. The types offered are the ones the view says are still needed. */
function MoreDocuments({ code, view, form, onView }: {
  code: string; view: PortalApplicationView; form: PortalApplicationForm; onView: (v: PortalApplicationView) => void;
}) {
  const { run, busy } = useAction();
  const [refusal, setRefusal] = useState<string | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [types, setTypes] = useState<Record<string, string>>({});
  const [captcha, setCaptcha] = useState<PortalCaptcha | null>(null);
  const [answer, setAnswer] = useState("");
  const room = Math.max(0, form.maxDocuments - view.documents.length);
  const pick = (fs: File[]) => {
    setRefusal(null);
    if (fs.length > room) { setRefusal(`At most ${room} more document${room === 1 ? "" : "s"} can be sent for this application.`); return; }
    const big = fs.find((f) => f.size > form.maxDocumentBytes);
    if (big) { setRefusal(`${big.name} is larger than ${Math.floor(form.maxDocumentBytes / 1024)} KB, the most this page takes.`); return; }
    setFiles(fs);
  };
  const send = () => run(async () => {
    setRefusal(null);
    try {
      if (!captcha?.challengeId) {
        setCaptcha(await portalApplication.captcha(code));
        setAnswer("");
        return null;
      }
      const spent = `${captcha.challengeId}:${answer.trim()}`;
      setCaptcha(null);
      setAnswer("");
      const docs = [];
      for (const f of files) {
        docs.push({ fileName: f.name, declaredType: types[f.name] || "", contentType: f.type || "application/octet-stream",
          contentBase64: await fileToBase64(f) });
      }
      const v = await portalApplication.moreDocuments(code, docs, spent);
      setFiles([]);
      setTypes({});
      onView(v);
      return v;
    } catch (e) {
      setRefusal(sentence(e));
      return null;
    }
  });
  return (
    <div className="stack mt-8" data-more-documents>
      <strong>{term("Send a missing document")}</strong>
      <MultiFileInput files={files} onChange={pick} ariaLabel="Missing documents" />
      {files.map((f) => (
        <Field key={f.name} label={`Document type of ${f.name}`}>
          <Select value={types[f.name] ?? ""} placeholder="Choose…" autoSingle={false} ariaLabel={`Document type of ${f.name}`}
            options={view.documentsRequired.map((t) => ({ code: t, label: humanizeKey(t) }))}
            onChange={(v) => setTypes((t) => ({ ...t, [f.name]: v }))} />
        </Field>
      ))}
      {captcha?.question && (
        <Field label="Check question" hint={captcha.question}>
          <input value={answer} onChange={(e) => setAnswer(e.target.value)} aria-label="Check answer (documents)" />
        </Field>
      )}
      {refusal && <RefusalNotice message={refusal} />}
      <div className="row">
        <Button onClick={send} busy={busy} disabled={files.length === 0 || (!!captcha?.question && !answer.trim())}>
          {captcha?.question ? "Send documents" : "Continue"}
        </Button>
      </div>
    </div>
  );
}
