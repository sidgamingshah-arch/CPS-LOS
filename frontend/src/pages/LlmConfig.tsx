/**
 * LLM Configuration — admin editor for the single governed LLM chokepoint that fronts every AI
 * capability. This is admin infrastructure, not an AI-drafting surface: the framing is governance
 * + deterministic. Provider `none` keeps every capability deterministic (no provider is called,
 * every figure path stays untouched). The API key is WRITE-ONLY — it is stored server-side and is
 * NEVER returned to the browser; a badge only reports whether one is set.
 *
 * Save flow mirrors the AI-Governance screen: PUT the config, then fan a cache-invalidate across
 * every service so the change is live at once. Writes are audited server-side under the actor.
 */
import { useEffect, useState } from "react";
import { llm } from "../api";
import { useApp } from "../app-context";
import { Badge, Button, Card, DeterministicBadge, Field, InfoDot, Select, useAsync } from "../ui";

const PROVIDERS = [
  { code: "none", label: "none — every capability stays deterministic" },
  { code: "openai", label: "openai" },
  { code: "anthropic", label: "anthropic" },
  { code: "azure-openai", label: "azure-openai" },
];

type CapRow = { key: string; model: string };

export default function LlmConfig() {
  const { actor, notify } = useApp();
  const loaded = useAsync(() => llm.getConfig(), []);

  const [provider, setProvider] = useState("none");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [timeoutMs, setTimeoutMs] = useState("");
  const [maxTokens, setMaxTokens] = useState("");
  const [temperature, setTemperature] = useState("");
  const [anthropicVersion, setAnthropicVersion] = useState("");
  const [azureApiVersion, setAzureApiVersion] = useState("");
  const [capRows, setCapRows] = useState<CapRow[]>([]);
  const [apiKey, setApiKey] = useState("");
  const [apiKeySet, setApiKeySet] = useState(false);
  const [busy, setBusy] = useState(false);

  // Seed the editable form from the masked config once it loads (and after a save reload). The
  // key input is deliberately left blank — the stored key is never returned, so there is nothing
  // to prefill; leaving it blank means "keep the current key".
  useEffect(() => {
    const c = loaded.data;
    if (!c) return;
    setProvider(c.provider ?? "none");
    setBaseUrl(c.baseUrl ?? "");
    setModel(c.model ?? "");
    setTimeoutMs(c.timeoutMs != null ? String(c.timeoutMs) : "");
    setMaxTokens(c.maxTokens != null ? String(c.maxTokens) : "");
    setTemperature(c.temperature != null ? String(c.temperature) : "");
    setAnthropicVersion(c.anthropicVersion ?? "");
    setAzureApiVersion(c.azureApiVersion ?? "");
    setCapRows(Object.entries(c.capabilityModels ?? {}).map(([k, v]) => ({ key: k, model: String(v) })));
    setApiKeySet(!!c.apiKeySet);
    setApiKey("");
  }, [loaded.data]);

  const setCap = (i: number, patch: Partial<CapRow>) =>
    setCapRows((rows) => rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const addCap = () => setCapRows((rows) => [...rows, { key: "", model: "" }]);
  const removeCap = (i: number) => setCapRows((rows) => rows.filter((_, j) => j !== i));

  async function save() {
    setBusy(true);
    try {
      const capabilityModels: Record<string, string> = {};
      for (const r of capRows) {
        const k = r.key.trim();
        if (k) capabilityModels[k] = r.model.trim();
      }
      const body: any = {
        provider,
        baseUrl: baseUrl.trim(),
        model: model.trim(),
        anthropicVersion: anthropicVersion.trim(),
        azureApiVersion: azureApiVersion.trim(),
        capabilityModels,
      };
      if (timeoutMs.trim() !== "") body.timeoutMs = Number(timeoutMs);
      if (maxTokens.trim() !== "") body.maxTokens = Number(maxTokens);
      if (temperature.trim() !== "") body.temperature = Number(temperature);
      // Only send apiKey when the admin actually typed one — blank keeps the stored key.
      if (apiKey.trim() !== "") body.apiKey = apiKey;
      await llm.saveConfig(body, actor);
      await llm.invalidateCaches();
      notify("LLM configuration saved");
      setApiKey("");
      loaded.reload();
    } catch (e: any) {
      notify(e.message, true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid">
      <div className="gov-banner">
        <h3>
          Governed LLM chokepoint — one config for every AI capability. <InfoDot text={<>
            Every governed AI capability calls the LLM through a single chokepoint. This screen
            configures that chokepoint: provider, endpoint, model, limits and per-capability model
            overrides. Provider <b>none</b> keeps every capability <b>deterministic</b> — no
            provider is contacted and no figure path is affected. The API key is stored
            server-side and is <b>never returned</b> to the browser.
          </>} />
        </h3>
        <div className="gb-chips">
          <span className="gb-chip"><b>PROVIDER none</b> = fully deterministic</span>
          <span className="gb-chip"><b>API KEY</b> write-only · never returned</span>
          <span className="gb-chip"><b>SAVE</b> invalidates every service cache</span>
        </div>
      </div>

      {loaded.loading && <Card title="LLM configuration"><div className="loading">Loading…</div></Card>}
      {loaded.error && <Card title="LLM configuration"><div className="alert err">{loaded.error}</div></Card>}

      {loaded.data && (
        <>
          <Card
            title="Provider & endpoint"
            sub="Choose the provider that fronts every AI capability. Selecting none keeps the whole platform deterministic."
            right={<DeterministicBadge label={provider === "none" ? "DETERMINISTIC (none)" : "PROVIDER ACTIVE"} />}
          >
            <div className="grid cols-2">
              <Field label="Provider" hint="none disables every LLM call — capabilities run deterministically.">
                <Select value={provider} onChange={setProvider} options={PROVIDERS} autoSingle={false} />
              </Field>
              <Field label="Model" hint="Default model id used when a capability has no override below.">
                <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="e.g. gpt-4o / claude-opus-4-8" />
              </Field>
              <Field label="Base URL" hint="Provider API base URL (or your Azure resource endpoint).">
                <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://…" />
              </Field>
            </div>
          </Card>

          <Card title="Call limits" sub="Deterministic guard-rails applied to every LLM call.">
            <div className="grid cols-3">
              <Field label="Timeout (ms)" hint="Per-call timeout in milliseconds.">
                <input type="number" step="1" min="0" value={timeoutMs}
                  onChange={(e) => setTimeoutMs(e.target.value)} placeholder="e.g. 30000" />
              </Field>
              <Field label="Max tokens" hint="Upper bound on completion tokens per call.">
                <input type="number" step="1" min="0" value={maxTokens}
                  onChange={(e) => setMaxTokens(e.target.value)} placeholder="e.g. 2048" />
              </Field>
              <Field label="Temperature" hint="Sampling temperature (0 = deterministic sampling).">
                <input type="number" step="0.1" value={temperature}
                  onChange={(e) => setTemperature(e.target.value)} placeholder="e.g. 0.2" />
              </Field>
            </div>
          </Card>

          <Card
            title="API versions"
            sub="These are API versions, NOT model names — they select the provider's wire protocol."
          >
            <div className="grid cols-2">
              <Field label="Anthropic version" hint="anthropic-version header (e.g. 2023-06-01). API version, not a model.">
                <input value={anthropicVersion} onChange={(e) => setAnthropicVersion(e.target.value)} placeholder="2023-06-01" />
              </Field>
              <Field label="Azure API version" hint="Azure OpenAI api-version query param (e.g. 2024-06-01). API version, not a model.">
                <input value={azureApiVersion} onChange={(e) => setAzureApiVersion(e.target.value)} placeholder="2024-06-01" />
              </Field>
            </div>
          </Card>

          <Card
            title="Per-capability model overrides"
            sub="Optional. Route a specific capability tag (e.g. copilot, commentary, doc-extract) to a different model. Capabilities without an override use the default model above."
            right={<Button kind="ghost" onClick={addCap}>＋ Add override</Button>}
          >
            {capRows.length === 0 ? (
              <div className="muted">No overrides — every capability uses the default model.</div>
            ) : (
              <div className="grid">
                {capRows.map((r, i) => (
                  <div key={i} style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
                    <div style={{ flex: 1 }}>
                      <Field label="Capability tag">
                        <input value={r.key} onChange={(e) => setCap(i, { key: e.target.value })}
                          placeholder="e.g. copilot" />
                      </Field>
                    </div>
                    <div style={{ flex: 1 }}>
                      <Field label="Model">
                        <input value={r.model} onChange={(e) => setCap(i, { model: e.target.value })}
                          placeholder="e.g. gpt-4o-mini" />
                      </Field>
                    </div>
                    <Button kind="danger" onClick={() => removeCap(i)}>Remove</Button>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card
            title="API key"
            sub="Stored server-side and never returned to the browser. Leave blank to keep the current key."
            right={<Badge kind={apiKeySet ? "ok" : "warn"}>{apiKeySet ? "key set" : "no key"}</Badge>}
          >
            <Field label="API key (write-only)" hint="Leave blank to keep the current key. The stored value is never displayed.">
              <input type="password" autoComplete="off" value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={apiKeySet ? "•••••••• (unchanged)" : "no key stored — paste one to set it"} />
            </Field>
          </Card>

          <Card title="" sub="">
            <div className="flexbetween">
              <div className="sub">
                Saving writes the config (audited under <span className="mono">{actor}</span>) and then invalidates every
                service's cached config so the change takes effect immediately. Provider <b>none</b> keeps every
                capability deterministic.
              </div>
              <Button onClick={save} busy={busy}>Save LLM configuration</Button>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
