// Print every docs/demo-case/html/*.html to docs/demo-case/documents/*.pdf with Chromium.
// Usage (from the repo root): node docs/demo-case/render_pdfs.mjs
import { createRequire } from "module";
import fs from "fs";
import path from "path";
const require = createRequire(path.resolve("frontend/package.json"));
const { chromium } = require("playwright");

const HERE = path.dirname(new URL(import.meta.url).pathname);
const SRC = path.join(HERE, "html");
const OUT = path.join(HERE, "documents");
fs.mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage();
for (const f of fs.readdirSync(SRC).filter((x) => x.endsWith(".html")).sort()) {
  await page.goto("file://" + path.join(SRC, f));
  await page.pdf({ path: path.join(OUT, f.replace(/\.html$/, ".pdf")), format: "A4", printBackground: true });
  console.log("pdf", f.replace(/\.html$/, ".pdf"));
}
await browser.close();
