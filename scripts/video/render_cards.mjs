#!/usr/bin/env node
/**
 * render_cards.mjs — renders the walkthrough video's title cards (1920x1080 PNG) from a JSON list:
 *   [{ "name": "open", "kicker": "...", "title": "...", "sub": "...", "foot": "..." }, ...]
 *   node scripts/video/render_cards.mjs <cards.json> <out dir>
 */
import { createRequire } from "module";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.join(HERE, "../../frontend/package.json"));
const { chromium } = require("playwright");
const [, , list, out] = process.argv;
const cards = JSON.parse(fs.readFileSync(list, "utf8"));
fs.mkdirSync(out, { recursive: true });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// The app's own bundled type (frontend/src/assets/fonts), so the cards match the screens.
const FONTS = path.resolve(HERE, "../../frontend/src/assets/fonts");
// Embedded as data URIs: a page set with setContent cannot fetch file:// fonts.
const face = (fam, w, f) => `@font-face{font-family:"${fam}";font-weight:${w};src:url("data:font/woff2;base64,${fs.readFileSync(path.join(FONTS, f)).toString("base64")}") format("woff2")}`;
const FACES = [face("DM Sans", 400, "dm-sans-latin-400-normal.woff2"), face("DM Sans", 500, "dm-sans-latin-500-normal.woff2"),
  face("DM Sans", 600, "dm-sans-latin-600-normal.woff2"), face("Manrope", 700, "manrope-latin-700-normal.woff2"),
  face("Manrope", 800, "manrope-latin-800-normal.woff2"), face("DM Sans", 400, "dm-sans-latin-ext-400-normal.woff2")].join("\n");
const html = (c) => `<!doctype html><html><head><meta charset="utf-8"><style>
  ${FACES}
  html,body{margin:0;width:1920px;height:1080px;overflow:hidden}
  body{font-family:"DM Sans",system-ui,sans-serif;color:#f8fafc;
    background:radial-gradient(1100px 700px at 80% 22%,#2a5a53 0%,rgba(42,90,83,0) 62%),linear-gradient(135deg,#132f2d 0%,#193e3b 55%,#20504a 100%)}
  .title,.logo{font-family:Manrope,"DM Sans",sans-serif}
  .wrap{position:absolute;left:180px;right:180px;top:0;bottom:0;display:flex;flex-direction:column;justify-content:center}
  .logo{width:84px;height:84px;border-radius:20px;background:#256c5e;display:flex;align-items:center;justify-content:center;
    font-weight:700;font-size:44px;margin-bottom:56px;box-shadow:0 10px 40px rgba(0,0,0,.25)}
  .kicker{font-size:30px;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#9abdb2;margin-bottom:26px}
  .title{font-size:${c.big ? 104 : 92}px;font-weight:800;line-height:1.06;letter-spacing:-.03em;max-width:1500px}
  .sub{font-size:40px;font-weight:500;line-height:1.35;color:#cfe2da;margin-top:34px;max-width:1450px}
  .rule{width:120px;height:6px;border-radius:3px;background:#58a99b;margin-top:56px}
  .foot{position:absolute;left:180px;bottom:90px;font-size:28px;color:#afc8bf;letter-spacing:.02em}
  .lanes{display:flex;gap:28px;margin-top:44px;flex-wrap:wrap}
  .lane{font-size:34px;font-weight:600;padding:16px 26px;border-radius:14px;background:rgba(255,255,255,.08);border:2px solid rgba(255,255,255,.14)}
  .lane b{display:inline-block;width:16px;height:16px;border-radius:50%;margin-right:14px;vertical-align:middle}
</style></head><body><div class="wrap">
  ${c.logo ? '<div class="logo">H</div>' : ""}
  ${c.kicker ? `<div class="kicker">${esc(c.kicker)}</div>` : ""}
  <div class="title">${esc(c.title)}</div>
  ${c.sub ? `<div class="sub">${esc(c.sub)}</div>` : ""}
  ${c.lanes ? `<div class="lanes">${c.lanes.map(([color, t]) => `<div class="lane"><b style="background:${color}"></b>${esc(t)}</div>`).join("")}</div>` : '<div class="rule"></div>'}
</div>${c.foot ? `<div class="foot">${esc(c.foot)}</div>` : ""}</body></html>`;
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
for (const c of cards) {
  await page.setContent(html(c), { waitUntil: "load" });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(out, `${c.name}.png`) });
}
await browser.close();
console.log(`${cards.length} cards → ${out}`);
