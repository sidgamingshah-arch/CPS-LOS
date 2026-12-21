/**
 * Theme N — the pure branding rule (no DOM, no fetch): which Studio tokens a BRANDING record may set, the CSS variables
 * each one writes, and the compiled form the shell reads. Mirrors config-service `BrandingValidator` (the server is the
 * gate; this only refuses to APPLY anything outside the same whitelist). The provenance lanes (--ai / --human / --det)
 * are never brandable. With no record — or `active: false` — `compileBranding` is null and the UI is the shipped look.
 */
export type Branding = {
  productName: string;
  tagline: string | null;
  logo: { dataUri: string; alt: string } | null;
  vars: Record<string, string>;
};

/** Brandable token → the CSS custom properties it writes on <html>. */
export const BRAND_TOKENS: Record<string, string[]> = {
  page: ["--page"],
  canvas: ["--canvas"],
  ink: ["--ink"],
  body: ["--body"],
  "ocean-8": ["--ocean-8", "--ocean-6"],   // the accent; the primary button paints in --ocean-6
  "ocean-7": ["--ocean-7"],
  "accent-ink": ["--accent-ink"],
  "accent-quiet": ["--accent-quiet"],
  "brand-deep": ["--brand-deep", "--surface-dark"],
  "brand-deep-line": ["--brand-deep-line", "--surface-dark-2"],
  "hero-ink": ["--hero-ink", "--on-dark-soft"],
};

const HEX = /^#[0-9a-fA-F]{6}$/;
const LOGO = /^data:image\/(png|jpeg);base64,[A-Za-z0-9+/=\s]+$/;
const PLAIN = (s: unknown, max: number): string | null =>
  typeof s === "string" && s.trim() && s.trim().length <= max && !/[<>]/.test(s) ? s.trim() : null;

/** The shell's branding from a BRANDING payload (or the pre-login `branding` block); null = the shipped look. */
export function compileBranding(payload: any): Branding | null {
  if (!payload || typeof payload !== "object" || payload.active === false) return null;
  const productName = PLAIN(payload.productName, 40);
  if (!productName) return null;
  const vars: Record<string, string> = {};
  const pal = payload.palette && typeof payload.palette === "object" ? payload.palette : {};
  for (const [k, v] of Object.entries(pal)) {
    const key = k.replace(/^--/, "");
    const targets = BRAND_TOKENS[key];
    if (!targets || typeof v !== "string" || !HEX.test(v.trim())) continue;
    for (const t of targets) vars[t] = v.trim().toLowerCase();
  }
  const l = payload.logo;
  const logo = l && typeof l.dataUri === "string" && LOGO.test(l.dataUri.trim()) && PLAIN(l.alt, 80)
    ? { dataUri: l.dataUri.trim(), alt: PLAIN(l.alt, 80)! } : null;
  return { productName, tagline: PLAIN(payload.tagline, 60), logo, vars };
}

/** Every CSS variable branding can ever write (used to clear them all). */
export const ALL_BRAND_VARS: string[] = Object.values(BRAND_TOKENS).flat();
