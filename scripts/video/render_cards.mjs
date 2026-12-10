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
const html = (c) => `<!doctype html><html><head><meta charset="utf-8"><style>
  html,body{margin:0;width:1920px;height:1080px;overflow:hidden}
  body{font-family:Inter,system-ui,sans-serif;color:#f8fafc;
    background:radial-gradient(1200px 700px at 78% 20%,#15576b 0%,rgba(21,87,107,0) 60%),linear-gradient(135deg,#0a2533 0%,#0d3b4c 55%,#0f4d5f 100%)}
  .wrap{position:absolute;left:180px;right:180px;top:0;bottom:0;display:flex;flex-direction:column;justify-content:center}
  .logo{width:84px;height:84px;border-radius:20px;background:#1a7f95;display:flex;align-items:center;justify-content:center;
    font-weight:700;font-size:44px;margin-bottom:56px;box-shadow:0 10px 40px rgba(0,0,0,.25)}
  .kicker{font-size:30px;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:#7dd3e6;margin-bottom:26px}
  .title{font-size:${c.big ? 104 : 92}px;font-weight:700;line-height:1.06;letter-spacing:-.02em;max-width:1500px}
  .sub{font-size:40px;font-weight:500;line-height:1.35;color:#cbe7ef;margin-top:34px;max-width:1450px}
  .rule{width:120px;height:6px;border-radius:3px;background:#36b3cc;margin-top:56px}
  .foot{position:absolute;left:180px;bottom:90px;font-size:28px;color:#9cc9d6;letter-spacing:.02em}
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
