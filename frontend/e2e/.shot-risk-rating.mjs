// Scratch screenshot helper for the risk-rating unit (not committed).
// usage: node e2e/.shot-risk-rating.mjs <outdir> <view> <ref> <width> [tab] [actor]
import { BASE, launch, login } from "./e2e_common.mjs";
const [outDir, view, ref, width = "1440", tab, actor] = process.argv.slice(2);
const w = Number(width);
const { browser, page } = await launch({ width: w, height: w < 500 ? 844 : 900 });
const errors = [];
page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") errors.push(`${m.type()}: ${m.text()}`); });
page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
await login(page, actor || undefined);
const hash = `#/${view}${ref && ref !== "-" ? `/${ref}` : ""}${tab ? `?focus=tab:${tab}` : ""}`;
await page.goto(`${BASE}/${hash}`, { waitUntil: "domcontentloaded" });
await page.waitForTimeout(3500);
const file = `${outDir}/${view}-${tab || "main"}-${w}.png`;
await page.screenshot({ path: file, fullPage: true });
const info = await page.evaluate(() => ({
  h1: document.querySelector(".page-header h1")?.textContent,
  sw: document.body.scrollWidth, iw: innerWidth,
  ai: Array.from(document.querySelectorAll(".content .gov-badge.ai")).map((e) => e.textContent),
  unstated: Array.from(document.querySelectorAll(".content .gov-badge.unstated")).map((e) => e.textContent),
}));
console.log(file, JSON.stringify(info));
for (const e of errors.slice(0, 12)) console.log("  ", e.slice(0, 300));
await browser.close();
