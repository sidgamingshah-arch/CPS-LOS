/**
 * LLM Configuration — admin editor for the single governed LLM chokepoint that fronts every AI
 * capability. This is admin infrastructure, not an AI-drafting surface: provider `none` keeps every
 * capability deterministic (no provider is called, every figure path stays untouched). The API key
 * is WRITE-ONLY — it is stored server-side and is NEVER returned to the browser; a chip only
 * reports whether one is set.
 *
 * Save flow: confirm with a summary of what changes (a none → live switch is called out), PUT the
 * config, then fan a cache-invalidate across every service so the change is live at once. Writes
 * are audited server-side under the signed-in actor. A second-human gate on this save is deferred.
 */
import { useEffect, useMemo, useState } from "react";
import { llm, type LlmConfig as LlmConfigT } from "../api";
import { useApp } from "../app-context";
import {
  AsyncState, Badge, Button, Card, DegradedNotice, Field, NavLink, Notice, PageHeader,
  Select, StatusChip, useAction, useAsync,
} from "../ui";

const PROVIDERS = [
  { code: "none", label: "none — every capability stays deterministic" },
  { code: "openai", label: "openai" },
  { code: "anthropic", label: "anthropic" },
  { code: "azure-openai", label: "azure-openai" },
];

type CapRow = { key: string; model: string };
type Change = { what: string; from: string; to: string };

const INFO = (
  <>
    Every governed AI capability calls a model through a single chokepoint. This screen configures
    it: provider, endpoint, model, call limits and per-capability model overrides. Provider <b>none</b>{" "}
    keeps every capability <b>deterministic</b> — no provider is contacted and no figure path is
    affected. The API key is stored server-side and is <b>never returned</b> to the browser. Saving
    invalidates every service's cached configuration so the change takes effect immediately.
  </>
);

/** The provider chip of the SAVED configuration (contract §3.1: provider state is not a figure). */
function ProviderChip({ provider }: { provider?: string | null }) {
  const p = String(provider ?? "none").trim() || "none";
  if (p === "none") return <Badge kind="info">PROVIDER · NONE · NO MODEL CALLS</Badge>;
  return <Badge kind="warn">MODEL PROVIDER · {p} · ACTIVE</Badge>;
}

export default function LlmConfig() {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const loaded = useAsync(() => llm.getConfig(), []);
  // The capability tags the chokepoint has actually recorded — the per-capability override map is
  // keyed by THAT tag (LlmRequest.capability), which is not always the AI Governance key.
  const usage = useAsync(() => llm.usageSummary(), []);

  const [provider, setProvider] = useState("none");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [modelLabel, setModelLabel] = useState("");
  const [timeoutMs, setTimeoutMs] = useState("");
  const [maxTokens, setMaxTokens] = useState("");
  const [temperature, setTemperature] = useState("");
  const [anthropicVersion, setAnthropicVersion] = useState("");
  const [azureApiVersion, setAzureApiVersion] = useState("");
  const [capRows, setCapRows] = useState<CapRow[]>([]);
  const [apiKey, setApiKey] = useState("");
  const [apiKeySet, setApiKeySet] = useState(false);
  // Runtime TLS trust for the endpoint's CA chain — no truststore surgery, no restart.
  const [caBundle, setCaBundle] = useState("");
  const [trustStore, setTrustStore] = useState("");
  const [trustStorePassword, setTrustStorePassword] = useState("");
  const [insecureSkipVerify, setInsecureSkipVerify] = useState(false);

  // Seed the editable form from the masked config once it loads (and after a save reload). The
  // key input is deliberately left blank — the stored key is never returned, so there is nothing
  // to prefill; leaving it blank means "keep the current key".
  useEffect(() => {
    const c = loaded.data;
    if (!c) return;
    setProvider(c.provider ?? "none");
    setBaseUrl(c.baseUrl ?? "");
    setModel(c.model ?? "");
    setModelLabel(c.modelLabel ?? "");
    setTimeoutMs(c.timeoutMs != null ? String(c.timeoutMs) : "");
    setMaxTokens(c.maxTokens != null ? String(c.maxTokens) : "");
    setTemperature(c.temperature != null ? String(c.temperature) : "");
    setAnthropicVersion(c.anthropicVersion ?? "");
    setAzureApiVersion(c.azureApiVersion ?? "");
    setCapRows(Object.entries(c.capabilityModels ?? {}).map(([k, v]) => ({ key: k, model: String(v) })));
    setApiKeySet(!!c.apiKeySet);
    setApiKey("");
    // CA-trust fields are carried in the same LLM_CONFIG payload map. They may not be returned by the
    // masked GET (server-side whitelist), so tolerate their absence — cast rather than widen the type.
    const cx = c as any;
    setCaBundle(cx.caBundle ?? "");
    setTrustStore(cx.trustStore ?? "");
    setInsecureSkipVerify(!!cx.insecureSkipVerify);
    setTrustStorePassword("");
  }, [loaded.data]);

  const setCap = (i: number, patch: Partial<CapRow>) =>
    setCapRows((rows) => rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const addCap = () => setCapRows((rows) => [...rows, { key: "", model: "" }]);
  const removeCap = (i: number) => setCapRows((rows) => rows.filter((_, j) => j !== i));

  const capabilityModels = useMemo(() => {
    const out: Record<string, string> = {};
    for (const r of capRows) {
      const k = r.key.trim();
      if (k) out[k] = r.model.trim();
    }
    return out;
  }, [capRows]);

  const tagOptions = useMemo(() => {
    const tags = new Set<string>((usage.data?.byCapability ?? []).map((c) => c.capability).filter(Boolean));
    for (const r of capRows) if (r.key.trim()) tags.add(r.key.trim());
    return Array.from(tags).sort().map((t) => ({ code: t, label: t }));
  }, [usage.data, capRows]);

  function buildBody(): any {
    const body: any = {
      provider,
      baseUrl: baseUrl.trim(),
      model: model.trim(),
      modelLabel: modelLabel.trim(),
      anthropicVersion: anthropicVersion.trim(),
      azureApiVersion: azureApiVersion.trim(),
      capabilityModels,
      // Runtime CA-trust — threaded straight into the LLM_CONFIG payload map.
      caBundle: caBundle.trim(),
      trustStore: trustStore.trim(),
      insecureSkipVerify,
    };
    if (timeoutMs.trim() !== "") body.timeoutMs = Number(timeoutMs);
    if (maxTokens.trim() !== "") body.maxTokens = Number(maxTokens);
    if (temperature.trim() !== "") body.temperature = Number(temperature);
    // Only send apiKey when the admin actually typed one — blank keeps the stored key.
    if (apiKey.trim() !== "") body.apiKey = apiKey;
    // trustStorePassword is a secret: only send when typed — blank keeps the stored value.
    if (trustStorePassword.trim() !== "") body.trustStorePassword = trustStorePassword;
    return body;
  }

  /** What this save changes against the saved configuration (secrets are named, never shown). */
  function changes(saved: LlmConfigT): Change[] {
    const out: Change[] = [];
    const sx = saved as any;
    const cmp = (what: string, a: unknown, b: unknown) => {
      const x = a == null ? "" : String(a);
      const y = b == null ? "" : String(b);
      if (x !== y) out.push({ what, from: x || "—", to: y || "—" });
    };
    cmp("Provider", saved.provider ?? "none", provider);
    cmp("Base URL", saved.baseUrl, baseUrl.trim());
    cmp("Default model", saved.model, model.trim());
    cmp("Model label", saved.modelLabel, modelLabel.trim());
    cmp("Timeout (ms)", saved.timeoutMs, timeoutMs.trim());
    cmp("Max tokens", saved.maxTokens, maxTokens.trim());
    cmp("Temperature", saved.temperature, temperature.trim());
    cmp("Anthropic version", saved.anthropicVersion, anthropicVersion.trim());
    cmp("Azure API version", saved.azureApiVersion, azureApiVersion.trim());
    const before = saved.capabilityModels ?? {};
    for (const k of new Set([...Object.keys(before), ...Object.keys(capabilityModels)])) {
      cmp(`Override · ${k}`, before[k], capabilityModels[k]);
    }
    cmp("CA bundle", sx.caBundle, caBundle.trim());
    cmp("Truststore path", sx.trustStore, trustStore.trim());
    cmp("Skip TLS verification", !!sx.insecureSkipVerify ? "on" : "off", insecureSkipVerify ? "on" : "off");
    if (apiKey.trim() !== "") out.push({ what: "API key", from: saved.apiKeySet ? "set" : "none", to: "replaced (not shown)" });
    if (trustStorePassword.trim() !== "") out.push({ what: "Truststore password", from: "kept", to: "replaced (not shown)" });
    return out;
  }

  function save(saved: LlmConfigT) {
    const diff = changes(saved);
    const from = String(saved.provider ?? "none");
    const goesLive = from === "none" && provider !== "none";
    const goesNone = from !== "none" && provider === "none";
    const goesInsecure = !(saved as any).insecureSkipVerify && insecureSkipVerify;
    return run(async () => {
      const r = await llm.saveConfig(buildBody(), actor);
      await llm.invalidateCaches();
      return r;
    }, {
      confirm: {
        title: "Save LLM configuration",
        tone: goesLive || goesInsecure ? "danger" : "default",
        confirmLabel: "Save configuration",
        wide: true,
        body: (
          <div className="stack gap-6">
            {goesLive && (
              <Notice kind="warn" title={`Switching from provider none to ${provider}`}>
                The platform stops being fully deterministic: every AI capability that is switched on will
                start sending prompts to {provider}. Figures of record are unaffected; advisory drafts will be
                model-drafted.
              </Notice>
            )}
            {goesNone && (
              <Notice kind="info" title="Switching to provider none">
                Every capability becomes deterministic — no provider will be contacted.
              </Notice>
            )}
            {goesInsecure && (
              <Notice kind="warn" title="TLS verification will be skipped">
                Certificate and hostname checks are disabled for the model endpoint. Development use only.
              </Notice>
            )}
            {diff.length === 0
              ? <div className="muted">No field changes — saving re-writes the same configuration and refreshes every service cache.</div>
              : (
                <ul className="mb-0">
                  {diff.map((c) => <li key={c.what}><b>{c.what}</b>: {c.from} → {c.to}</li>)}
                </ul>
              )}
          </div>
        ),
      },
      success: from !== provider
        ? `LLM configuration saved — provider ${provider}. Reload to refresh the page-header AI lanes.`
        : "LLM configuration saved",
      onDone: () => { setApiKey(""); setTrustStorePassword(""); loaded.reload(); },
    });
  }

  const tlsChip = insecureSkipVerify
    ? <StatusChip status="INSECURE" label="INSECURE · DEV ONLY" />
    : <Badge kind="info">{caBundle.trim() || trustStore.trim() ? "CUSTOM CA (+SYSTEM)" : "DEFAULT JVM TRUST"}</Badge>;

  return (
    <div className="stack">
      <PageHeader lanes={[]} info={INFO}
        status={loaded.data ? <ProviderChip provider={loaded.data.provider} /> : undefined}
        actions={<>
          <NavLink to="governance" kind="chip">AI Governance</NavLink>
          <NavLink to="llmusage" kind="chip">LLM Usage</NavLink>
        </>} />

      <AsyncState q={loaded} what="the LLM configuration">
        {(saved) => (
          <>
            <Card title="Provider & endpoint"
              sub="The provider that fronts every AI capability. Selecting none keeps the whole platform deterministic.">
              {provider !== (saved.provider ?? "none") && (
                <Notice kind="warn">Unsaved: the provider changes from {saved.provider ?? "none"} to {provider}.</Notice>
              )}
              <div className="form-grid">
                <Field label="Provider" hint="none disables every model call — capabilities run deterministically.">
                  <Select value={provider} onChange={setProvider} options={PROVIDERS} autoSingle={false} />
                </Field>
                <Field label="Model" hint="Default model id used when a capability has no override below.">
                  <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="the provider's model id" />
                </Field>
                <Field label="Model label" hint="Your label for the default model. Calls are priced by provider + this label (Master Data, LLM_PRICE); blank leaves their cost Not stated. A capability with its own override below is unlabelled.">
                  <input value={modelLabel} onChange={(e) => setModelLabel(e.target.value)} placeholder="e.g. bank-standard" />
                </Field>
                <Field label="Base URL" hint="Provider API base URL (or your Azure resource endpoint).">
                  <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://…" />
                </Field>
              </div>
            </Card>

            <Card title="Call limits" sub="Guard-rails applied to every model call.">
              <div className="form-grid">
                <Field label="Timeout (ms)" hint="Per-call timeout in milliseconds.">
                  <input type="number" step="1" min="0" value={timeoutMs}
                    onChange={(e) => setTimeoutMs(e.target.value)} placeholder="e.g. 30000" />
                </Field>
                <Field label="Max tokens" hint="Upper bound on completion tokens per call.">
                  <input type="number" step="1" min="0" value={maxTokens}
                    onChange={(e) => setMaxTokens(e.target.value)} placeholder="e.g. 2048" />
                </Field>
                <Field label="Temperature" hint="Sampling temperature (0 = least variation).">
                  <input type="number" step="0.1" value={temperature}
                    onChange={(e) => setTemperature(e.target.value)} placeholder="e.g. 0.2" />
                </Field>
              </div>
            </Card>

            <Card title="API versions"
              sub="These are API versions, not model names — they select the provider's wire protocol.">
              <div className="form-grid">
                <Field label="Anthropic version" hint="anthropic-version header (e.g. 2023-06-01). API version, not a model.">
                  <input value={anthropicVersion} onChange={(e) => setAnthropicVersion(e.target.value)} placeholder="2023-06-01" />
                </Field>
                <Field label="Azure API version" hint="Azure OpenAI api-version query param (e.g. 2024-06-01). API version, not a model.">
                  <input value={azureApiVersion} onChange={(e) => setAzureApiVersion(e.target.value)} placeholder="2024-06-01" />
                </Field>
              </div>
            </Card>

            <Card title="Per-capability model overrides"
              sub="Optional. Route one capability to a different model; the rest use the default model above. The capability is the tag the chokepoint records on LLM Usage."
              right={<Button kind="ghost" size="sm" onClick={addCap}>+ Add override</Button>}>
              {usage.error && (
                <DegradedNotice source="LLM Usage" error={usage.error}>
                  the recorded capability tags cannot be listed; existing overrides are kept
                </DegradedNotice>
              )}
              {capRows.length === 0 ? (
                <div className="muted">No overrides — every capability uses the default model.</div>
              ) : capRows.map((r, i) => (
                <div key={i} className="form-grid">
                  <Field label="Capability">
                    <Select value={r.key} onChange={(v) => setCap(i, { key: v })} options={tagOptions}
                      placeholder="Select a capability" autoSingle={false} />
                  </Field>
                  <Field label="Model">
                    <input value={r.model} onChange={(e) => setCap(i, { model: e.target.value })}
                      placeholder="the provider's model id" />
                  </Field>
                  <Field label="Remove">
                    <Button kind="danger" size="sm" onClick={() => removeCap(i)}>Remove override</Button>
                  </Field>
                </div>
              ))}
            </Card>

            <Card title="API key" sub="Stored server-side and never returned to the browser. Leave blank to keep the current key.">
              <div className="row mb-8"><Badge kind={apiKeySet ? "ok" : "warn"}>{apiKeySet ? "KEY SET" : "NO KEY"}</Badge></div>
              <Field label="API key (write-only)" hint="Leave blank to keep the current key. The stored value is never displayed.">
                <input type="password" autoComplete="off" value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={apiKeySet ? "•••••••• (unchanged)" : "no key stored — paste one to set it"} />
              </Field>
            </Card>

            <Card title="Endpoint TLS trust"
              sub="If the model endpoint's certificate chains to a corporate / root CA that is not in the JVM truststore, the handshake fails and AI enhancement degrades to deterministic output. Point Helix at that CA here — at runtime, no restart. Leave blank for the default JVM trust.">
              <div className="row mb-8">{tlsChip}</div>
              <div className="stack gap-6">
                <Field label="CA bundle (PEM path or inline PEM)" hint="Path to a PEM file, or paste the PEM text. Trusted ON TOP of the system default CAs — never replaces them.">
                  <textarea rows={3} value={caBundle} onChange={(e) => setCaBundle(e.target.value)}
                    placeholder="/etc/ssl/corp-root-ca.pem   —or—   -----BEGIN CERTIFICATE-----&#10;…&#10;-----END CERTIFICATE-----" />
                </Field>
                <div className="form-grid">
                  <Field label="Truststore path (JKS / PKCS12)" hint="Alternative to a PEM bundle: its certs are added on top of the system default CAs.">
                    <input value={trustStore} onChange={(e) => setTrustStore(e.target.value)} placeholder="/etc/ssl/corp-truststore.p12" />
                  </Field>
                  <Field label="Truststore password (write-only)" hint="Leave blank to keep the current value.">
                    <input type="password" autoComplete="off" value={trustStorePassword}
                      onChange={(e) => setTrustStorePassword(e.target.value)} placeholder="leave blank to keep current" />
                  </Field>
                </div>
                <Field label="Insecure: skip TLS verification (development only)" hint="Disables certificate and hostname verification for the model endpoint. Never use in production — prefer a CA bundle or truststore. Its use is logged and audited server-side.">
                  <label className="inline">
                    <input type="checkbox" checked={insecureSkipVerify}
                      onChange={(e) => setInsecureSkipVerify(e.target.checked)} />
                    <span>Trust any certificate (development only)</span>
                  </label>
                </Field>
              </div>
            </Card>

            <Card title="Save" sub="Writes the configuration (audited under your sign-in) and invalidates every service's cached configuration, so the change takes effect immediately.">
              <div className="btnrow">
                <Button onClick={() => save(saved)} busy={busy}>Save LLM configuration</Button>
              </div>
            </Card>
          </>
        )}
      </AsyncState>
    </div>
  );
}
