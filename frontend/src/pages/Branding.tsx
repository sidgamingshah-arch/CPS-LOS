/**
 * Branding (Theme N) — prepare the bank's BRANDING record: product name, tagline, a stored PNG / JPEG logo and the
 * Studio palette tokens, with a live WCAG AA contrast check (the same pairs config-service's BrandingValidator refuses
 * on). Submitting sends it to the Master Data approval queue; a second person approves it there (maker-checker) and only
 * then does it reach the colours, the brand mark, the sign-in page and the browser title. The provenance lane colours
 * (AI / human / deterministic) are not brandable. With no active record the shipped look stays.
 */
import { useEffect, useMemo, useState } from "react";
import { masters } from "../api";
import { useApp } from "../app-context";
import { Button, Card, DataTable, Field, KeyValue, MultiFileInput, NavLink, Notice, PageHeader, StatusChip, useAction } from "../ui";
import { BRAND_TOKENS } from "../branding-rules";

/** The shipped Studio values (studio.css) — what a token reads when the record leaves it unset. */
const SHIPPED: Record<string, string> = {
  page: "#f5f7fa", canvas: "#ffffff", ink: "#243445", body: "#4c5f6f", "ocean-8": "#256c5e", "ocean-7": "#1b564b",
  "accent-ink": "#236357", "accent-quiet": "#eaf3f0", "brand-deep": "#193e3b", "brand-deep-line": "#224a45", "hero-ink": "#afc8bf",
};
const TOKEN_LABEL: Record<string, string> = {
  page: "Page background", canvas: "Card background", ink: "Heading text", body: "Body text", "ocean-8": "Accent",
  "ocean-7": "Accent (pressed)", "accent-ink": "Accent text", "accent-quiet": "Accent tint", "brand-deep": "Dark block",
  "brand-deep-line": "Dark block line", "hero-ink": "Text on the dark block",
};
const PAIRS: [string, string][] = [
  ["ink", "page"], ["ink", "canvas"], ["body", "page"], ["body", "canvas"], ["accent-ink", "accent-quiet"],
  ["accent-ink", "canvas"], ["ocean-8", "canvas"], ["ocean-8", "page"], ["#ffffff", "ocean-8"], ["#ffffff", "ocean-7"],
  ["#ffffff", "brand-deep"], ["hero-ink", "brand-deep"],
];
const HEX = /^#[0-9a-fA-F]{6}$/;

function lum(hex: string) {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4)));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
export function contrast(a: string, b: string) {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

export default function Branding() {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const [productName, setProductName] = useState("");
  const [tagline, setTagline] = useState("");
  const [palette, setPalette] = useState<Record<string, string>>({});
  const [logo, setLogo] = useState<{ dataUri: string; alt: string } | null>(null);
  const [logoNote, setLogoNote] = useState<string | null>(null);
  const [active, setActive] = useState<any>(null);

  useEffect(() => {
    masters.active("BRANDING", "DEFAULT").then((r) => {
      setActive(r);
      const p = r?.payload ?? {};
      setProductName(p.productName ?? "");
      setTagline(p.tagline ?? "");
      setPalette(p.palette ?? {});
      setLogo(p.logo ?? null);
    }).catch(() => setActive(null));   // 404: no branding is active — the shipped look
  }, []);

  const effective = useMemo(() => ({ ...SHIPPED, ...Object.fromEntries(Object.entries(palette).filter(([, v]) => HEX.test(v))) }), [palette]);
  const checks = PAIRS.map(([fg, bg]) => {
    const f = fg.startsWith("#") ? fg : effective[fg];
    const r = contrast(f, effective[bg]);
    return { pair: `${fg.startsWith("#") ? "White" : TOKEN_LABEL[fg]} on ${TOKEN_LABEL[bg]}`, ratio: r, ok: r >= 4.5 };
  });
  const badFormat = Object.entries(palette).filter(([, v]) => v && !HEX.test(v)).map(([k]) => TOKEN_LABEL[k]);

  function pickLogo(files: File[]) {
    const f = files[0];
    setLogoNote(null);
    if (!f) return;
    if (!/^image\/(png|jpeg)$/.test(f.type)) { setLogoNote("Use a PNG or JPEG image (SVG is not accepted)."); return; }
    if (f.size > 8192) { setLogoNote(`The image is ${f.size} bytes; the limit is 8192.`); return; }
    const reader = new FileReader();
    reader.onload = () => setLogo({ dataUri: String(reader.result), alt: logo?.alt || productName || "Logo" });
    reader.readAsDataURL(f);
  }

  function submit() {
    const pal = Object.fromEntries(Object.entries(palette).filter(([, v]) => v));
    const payload: any = { productName: productName.trim(), palette: pal };
    if (tagline.trim()) payload.tagline = tagline.trim();
    if (logo) payload.logo = logo;
    run((input) => masters.submit("BRANDING", { recordKey: "DEFAULT", payload, comment: String(input?.comment ?? "") }, actor), {
      success: "Branding sent for approval — a second person approves it in Master Data",
      confirm: { title: "Send this branding for approval?", body: "It applies to every screen once a different person approves it.",
        consequence: "a BRANDING record waiting for a second person's approval",
        fields: [{ name: "comment", label: "Reason for the change", kind: "textarea", required: true }] },
    });
  }

  return (
    <div className="stack">
      <PageHeader lanes={["human"]} />
      <Card title="Branding in force">
        {active
          ? <KeyValue items={[["Product name", active.payload?.productName], ["Version", String(active.version)],
              ["Approved by", active.checker ?? "Not stated"], ["Status", <StatusChip key="s" status={active.payload?.active === false ? "RETIRED" : "ACTIVE"} />]]} />
          : <p className="muted">No branding is active: every screen shows the shipped look.</p>}
      </Card>
      <Card title="Prepare a branding" sub="Sent to the Master Data approval queue; nothing changes until a second person approves it">
        <Field label="Product name" required hint="1–40 characters; the brand mark, the sign-in page and the browser tab">
          <input value={productName} maxLength={40} onChange={(e) => setProductName(e.target.value)} aria-label="Product name" />
        </Field>
        <Field label="Tagline" hint="Optional, up to 60 characters">
          <input value={tagline} maxLength={60} onChange={(e) => setTagline(e.target.value)} aria-label="Tagline" />
        </Field>
        <Field label="Logo" hint="A PNG or JPEG of at most 8 KB, 16–256 px each side. Stored in the record, never linked.">
          <MultiFileInput multiple={false} accept="image/png,image/jpeg" onChange={pickLogo} buttonLabel="Choose a logo" ariaLabel="Logo" />
        </Field>
        {logoNote && <Notice kind="warn" title="Logo not used">{logoNote}</Notice>}
        {logo && (
          <Field label="Logo description (alt text)" required>
            <input value={logo.alt} maxLength={80} onChange={(e) => setLogo({ ...logo, alt: e.target.value })} aria-label="Logo description" />
          </Field>
        )}
        {logo && <p><img className="brand-logo-img" src={logo.dataUri} alt={logo.alt} /> <Button kind="ghost" size="sm" onClick={() => setLogo(null)}>Remove logo</Button></p>}
        <DataTable id="branding-palette" minimal rows={Object.keys(BRAND_TOKENS)} rowKey={(k) => k}
          columns={[
            { key: "token", header: "Colour", render: (k) => TOKEN_LABEL[k] },
            { key: "shipped", header: "Shipped", render: (k) => <span className="mono">{SHIPPED[k]}</span> },
            { key: "value", header: "Yours (#rrggbb, empty keeps the shipped one)", render: (k) => (
              <input className="mono" value={palette[k] ?? ""} placeholder={SHIPPED[k]} aria-label={`${TOKEN_LABEL[k]} colour`}
                onChange={(e) => setPalette({ ...palette, [k]: e.target.value.trim() })} />) },
          ]} />
        {badFormat.length > 0 && <Notice kind="warn" title="Not a #rrggbb colour">{badFormat.join(", ")}</Notice>}
        <DataTable id="branding-contrast" minimal rows={checks} rowKey={(c) => c.pair}
          columns={[
            { key: "pair", header: "Text pair" },
            { key: "ratio", header: "Contrast", align: "right", render: (c) => `${c.ratio.toFixed(2)} : 1` },
            { key: "ok", header: "WCAG AA (4.5 : 1)", render: (c) => <StatusChip status={c.ok ? "PASS" : "FAIL"} /> },
          ]} />
        <p className="muted">The AI, human and deterministic lane colours are not brandable: they say where a figure came from.</p>
        <Button busy={busy} disabled={!productName.trim() || checks.some((c) => !c.ok) || badFormat.length > 0} onClick={submit}>
          Send for approval
        </Button>
        <p><NavLink to="masters" kind="button">Open the Master Data approval queue</NavLink></p>
      </Card>
    </div>
  );
}
