#!/usr/bin/env node
/**
 * Theme M table-export selftest (pure, no browser): the hand-written .xlsx is a valid stored ZIP whose every entry's
 * CRC matches, text is an inline string (never a formula), a number is a numeric cell, XML-invalid characters are
 * dropped; the print page's FIRST head element is the nonce CSP, every value is escaped and no inline handler exists.
 * Imports src/table-export.ts directly (node strips its types).
 */
import { colName, crc32, printHtml, printHtmlSections, sheetName, xlsxBytes, xlsxWorkbook, zipStored } from "../src/table-export.ts";

let pass = 0, fail = 0;
const ok = (name, cond, detail = "") => {
  if (cond) pass++; else { fail++; console.log(`  FAIL  ${name} ${detail}`); }
};

/** Read a stored ZIP back through its central directory, checking every CRC. */
function unzip(bytes) {
  const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let eocd = -1;
  for (let i = bytes.length - 22; i >= 0; i--) if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  if (eocd < 0) throw new Error("no end-of-central-directory record");
  const count = dv.getUint16(eocd + 10, true);
  let p = dv.getUint32(eocd + 16, true);
  const out = {};
  const dec = new TextDecoder();
  for (let k = 0; k < count; k++) {
    if (dv.getUint32(p, true) !== 0x02014b50) throw new Error("bad central header");
    const crc = dv.getUint32(p + 16, true), size = dv.getUint32(p + 20, true), nlen = dv.getUint16(p + 28, true);
    const off = dv.getUint32(p + 42, true);
    const name = dec.decode(bytes.subarray(p + 46, p + 46 + nlen));
    const lnlen = dv.getUint16(off + 26, true), lxlen = dv.getUint16(off + 28, true);
    const data = bytes.subarray(off + 30 + lnlen + lxlen, off + 30 + lnlen + lxlen + size);
    out[name] = { text: dec.decode(data), crcOk: crc32(data) === crc };
    p += 46 + nlen;
  }
  return out;
}

ok("crc32 of 'abc'", crc32(new TextEncoder().encode("abc")) === 0x352441c2, crc32(new TextEncoder().encode("abc")).toString(16));
ok("column letters", colName(0) === "A" && colName(25) === "Z" && colName(26) === "AA" && colName(701) === "ZZ" && colName(702) === "AAA");
ok("sheet name rules", sheetName("Pipeline: Q3 / 2026 [draft]", "Data") === "Pipeline  Q3   2026  draft" && sheetName("", "Data") === "Data"
  && sheetName("x".repeat(40), "Data").length === 31);

const table = {
  title: "Pipeline <b>report</b>",
  headers: ["Reference", "Amount", "PAN", "Note"],
  rows: [
    ["HLX-1", 40000000, "XXXXXX234F", "=HYPERLINK(\"http://evil\")"],
    ["HLX-2", null, "XXXXXX999Z", "bell\u0007char & <tag>"],
    ["HLX-3", "Not stated", "", "+cmd"],
  ],
  notes: ["Money: INR (SINGLE_CURRENCY)", "PII masked per PII_MASKING_POLICY"],
};
const z = unzip(xlsxBytes(table));
const names = Object.keys(z).sort();
ok("workbook parts present", ["[Content_Types].xml", "_rels/.rels", "xl/_rels/workbook.xml.rels", "xl/styles.xml",
  "xl/workbook.xml", "xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"].every((n) => names.includes(n)), names.join(","));
ok("every entry's CRC matches", Object.values(z).every((e) => e.crcOk));
ok("no macro part, no vbaProject", !names.some((n) => /vba|macro|\.bin$/i.test(n)) && !z["[Content_Types].xml"].text.includes("macroEnabled"));
const s1 = z["xl/worksheets/sheet1.xml"].text;
ok("no formula cell anywhere", !/<f[ >]/.test(s1));
ok("a number is a numeric cell", s1.includes('<c r="B2"><v>40000000</v></c>'), s1.slice(0, 400));
ok("a value starting '=' is inline text", s1.includes('t="inlineStr"><is><t xml:space="preserve">=HYPERLINK(&quot;http://evil&quot;)</t>'));
ok("masked text exported as shown", s1.includes("XXXXXX234F") && !s1.includes("ABCDE1234F"));
ok("'Not stated' is text, a null is an empty cell", s1.includes(">Not stated<") && s1.includes('<c r="B3"/>'));
ok("XML-invalid control character dropped and & < escaped", s1.includes("bellchar &amp; &lt;tag&gt;") && !s1.includes("\u0007"));
ok("header row in bold style", s1.includes('<c r="A1" s="1" t="inlineStr">'));
ok("the notes sheet carries the basis", z["xl/worksheets/sheet2.xml"].text.includes("Money: INR (SINGLE_CURRENCY)"));
ok("the sheet name is escaped", z["xl/workbook.xml"].text.includes('name="Pipeline &lt;b&gt;report&lt; b&gt;"'));
ok("byte-reproducible for the same rows", Buffer.from(xlsxBytes(table)).equals(Buffer.from(xlsxBytes(table))));
ok("an empty archive is still valid", Object.keys(unzip(zipStored([]))).length === 0);

const html = printHtml({ ...table, rows: [...table.rows, ["<script>alert(1)</script>", 1, "x", "\"onload=x"]] }, "2026-12-22T00:00:00Z", "abc123");
const headStart = html.indexOf("<head>") + "<head>".length;
ok("the FIRST head element is the nonce CSP",
  html.slice(headStart).startsWith(`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'nonce-abc123'`));
ok("one script only, nonce'd", (html.match(/<script/g) || []).length === 1 && html.includes('<script nonce="abc123">'));
ok("a value's <script> is escaped", html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
ok("no inline event handler attribute", !/\son[a-z]+=/i.test(html.replace(/&quot;onload=x/g, "")));
ok("the title is escaped", html.includes("<title>Pipeline &lt;b&gt;report&lt;/b&gt; — Helix</title>"));
ok("the notes are on the page", html.includes("<li>Money: INR (SINGLE_CURRENCY)</li>"));
ok("numbers right-aligned", html.includes('<td class="num">40000000</td>'));

const wb = unzip(xlsxWorkbook([{ title: "Notes", headers: ["a"], rows: [[1]] }, { title: "DPD", headers: ["b"], rows: [[2]], notes: ["Basis SINGLE_CURRENCY"] },
  { title: "DPD", headers: ["c"], rows: [[3]] }], ["Dashboard as at X"]));
const wbx = wb["xl/workbook.xml"].text;
ok("a multi-table workbook: one sheet per table plus notes, names unique", (wbx.match(/<sheet /g) || []).length === 4
  && wbx.includes('name="DPD (2)"') && wbx.includes('name="Notes (2)"') && Object.values(wb).every((e) => e.crcOk), wbx);
ok("the notes sheet names the table each note belongs to", wb["xl/worksheets/sheet4.xml"].text.includes(">DPD<")
  && wb["xl/worksheets/sheet4.xml"].text.includes("Dashboard as at X"));
const sec = printHtmlSections("Portfolio <dashboard>", [{ title: "A&B", headers: ["h"], rows: [["v"]] }, { title: "C", headers: ["h"], rows: [] }], "t", "n1", ["note <x>"]);
ok("sections page: CSP first, headings escaped, page notes escaped", sec.slice(sec.indexOf("<head>") + 6).startsWith('<meta http-equiv="Content-Security-Policy"')
  && sec.includes("<h2>A&amp;B</h2>") && sec.includes("<li>note &lt;x&gt;</li>") && (sec.match(/<script/g) || []).length === 1);

console.log(`table-export selftest: ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
