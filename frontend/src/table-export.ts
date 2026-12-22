/**
 * Theme M: table exports a person takes away — an Excel workbook (.xlsx) and a print / Save-as-PDF page — built from
 * EXACTLY the values the screen shows: the caller passes the same headers (through `term()`) and the same basis
 * values (masked where PII_MASKING_POLICY says so) the CSV export uses. Nothing here reads a row, a unit or a
 * currency of its own.
 *
 * The workbook is hand-written (no dependency, no licence question): a stored (uncompressed) ZIP of the five
 * SpreadsheetML parts, every text cell an inline string — never a formula, never a macro — and a number a numeric
 * cell. The print page is a standalone HTML document in the APP's origin (a blob URL), so every value is
 * HTML-escaped and its FIRST head element is a nonce Content-Security-Policy that runs only its own print script.
 *
 * Pure (no DOM, no React): `scripts/table-export-selftest.mjs` imports it directly.
 */

export type ExportCell = string | number | null | undefined;

export type ExportTable = {
  /** The sheet / page title (a person's words, escaped). */
  title: string;
  headers: string[];
  rows: ExportCell[][];
  /** Lines stated beside the table: the currency basis, the scope, masking, "Not stated" meaning. */
  notes?: string[];
  /** Theme O: set ONLY while the UI language is right to left (absent = the default output, byte for byte). */
  rtl?: { lang: string };
};

/* ───────────────────────────── ZIP (stored) ───────────────────────────── */

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

export function crc32(bytes: Uint8Array): number {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** A ZIP archive with every entry STORED (method 0): what every spreadsheet reader accepts. */
export function zipStored(files: { name: string; data: Uint8Array }[]): Uint8Array {
  const enc = new TextEncoder();
  const chunks: Uint8Array[] = [];
  const central: Uint8Array[] = [];
  let offset = 0;
  // A fixed DOS date (1980-01-01 00:00): the archive is byte-reproducible for the same rows.
  const dosTime = 0, dosDate = (0 << 9) | (1 << 5) | 1;
  for (const f of files) {
    const name = enc.encode(f.name);
    const crc = crc32(f.data);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(6, 0x0800, true);          // UTF-8 names
    local.setUint16(8, 0, true);               // stored
    local.setUint16(10, dosTime, true);
    local.setUint16(12, dosDate, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, f.data.length, true);
    local.setUint32(22, f.data.length, true);
    local.setUint16(26, name.length, true);
    local.setUint16(28, 0, true);
    chunks.push(new Uint8Array(local.buffer), name, f.data);
    const cen = new DataView(new ArrayBuffer(46));
    cen.setUint32(0, 0x02014b50, true);
    cen.setUint16(4, 20, true);
    cen.setUint16(6, 20, true);
    cen.setUint16(8, 0x0800, true);
    cen.setUint16(10, 0, true);
    cen.setUint16(12, dosTime, true);
    cen.setUint16(14, dosDate, true);
    cen.setUint32(16, crc, true);
    cen.setUint32(20, f.data.length, true);
    cen.setUint32(24, f.data.length, true);
    cen.setUint16(28, name.length, true);
    cen.setUint32(42, offset, true);
    central.push(new Uint8Array(cen.buffer), name);
    offset += 30 + name.length + f.data.length;
  }
  const cenSize = central.reduce((n, c) => n + c.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, files.length, true);
  end.setUint16(10, files.length, true);
  end.setUint32(12, cenSize, true);
  end.setUint32(16, offset, true);
  const all = [...chunks, ...central, new Uint8Array(end.buffer)];
  const out = new Uint8Array(all.reduce((n, c) => n + c.length, 0));
  let p = 0;
  for (const c of all) { out.set(c, p); p += c.length; }
  return out;
}

/* ───────────────────────────── SpreadsheetML ───────────────────────────── */

/** XML-escape, dropping the control characters XML 1.0 cannot carry (a sheet with one will not open). */
export function xmlText(s: string): string {
  return s
    // eslint-disable-next-line no-control-regex
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\uFFFE\uFFFF]/g, "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** A1-style column letters: 0 → A, 25 → Z, 26 → AA. */
export function colName(i: number): string {
  let s = "";
  for (let n = i + 1; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
}

function cellXml(ref: string, v: ExportCell, style?: number): string {
  const s = style ? ` s="${style}"` : "";
  if (typeof v === "number" && Number.isFinite(v)) return `<c r="${ref}"${s}><v>${v}</v></c>`;
  const text = v == null ? "" : String(v);
  if (text === "") return `<c r="${ref}"${s}/>`;
  // An inline string is text, never a formula: a value starting "=" stays the characters "=…".
  return `<c r="${ref}"${s} t="inlineStr"><is><t xml:space="preserve">${xmlText(text)}</t></is></c>`;
}

function sheetXml(headers: string[], rows: ExportCell[][], rtl = false): string {
  const out: string[] = [];
  out.push(`<row r="1">${headers.map((h, i) => cellXml(`${colName(i)}1`, h, 1)).join("")}</row>`);
  rows.forEach((r, ri) => {
    const n = ri + 2;
    out.push(`<row r="${n}">${r.map((v, ci) => cellXml(`${colName(ci)}${n}`, v)).join("")}</row>`);
  });
  return `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView${rtl ? ' rightToLeft="1"' : ""} workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetData>${out.join("")}</sheetData></worksheet>`;
}

/** Excel's sheet-name rules: at most 31 characters, none of []:*?/\ . */
export function sheetName(s: string, fallback: string): string {
  const t = s.replace(/[[\]:*?/\\]/g, " ").trim().slice(0, 31);
  return t || fallback;
}

const STYLES = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>`;

/** The workbook bytes: sheet 1 the table, the last sheet the notes stated beside it. */
export function xlsxBytes(t: ExportTable): Uint8Array {
  return xlsxWorkbook([t]);
}

/** A workbook of several tables (one sheet each, names made unique) plus one notes sheet carrying every table's notes. */
export function xlsxWorkbook(tables: ExportTable[], extraNotes: string[] = []): Uint8Array {
  const enc = new TextEncoder();
  const used = new Set<string>();
  const unique = (base: string) => {
    let n = base, i = 2;
    while (used.has(n.toLowerCase())) { const suf = ` (${i++})`; n = base.slice(0, 31 - suf.length) + suf; }
    used.add(n.toLowerCase());
    return n;
  };
  const sheets = tables.map((t, i) => ({ name: unique(sheetName(t.title, `Data ${i + 1}`)), xml: sheetXml(t.headers, t.rows, !!t.rtl) }));
  const notes: ExportCell[][] = [];
  for (const n of extraNotes) notes.push(["", n]);
  for (const t of tables) for (const n of t.notes ?? []) notes.push([t.title, n]);
  sheets.push({ name: unique("Notes"), xml: sheetXml(["Table", "Export notes"], notes, tables.some((t) => !!t.rtl)) });
  const overrides = sheets.map((_, i) => `<Override PartName="/xl/worksheets/sheet${i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`).join("");
  const sheetEls = sheets.map((sh, i) => `<sheet name="${xmlText(sh.name)}" sheetId="${i + 1}" r:id="rId${i + 1}"/>`).join("");
  const rels = sheets.map((_, i) => `<Relationship Id="rId${i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet${i + 1}.xml"/>`).join("");
  const files = [
    { name: "[Content_Types].xml", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>${overrides}<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>`) },
    { name: "_rels/.rels", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>`) },
    { name: "xl/workbook.xml", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>${sheetEls}</sheets></workbook>`) },
    { name: "xl/_rels/workbook.xml.rels", data: enc.encode(`<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">${rels}<Relationship Id="rId${sheets.length + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>`) },
    { name: "xl/styles.xml", data: enc.encode(STYLES) },
    ...sheets.map((sh, i) => ({ name: `xl/worksheets/sheet${i + 1}.xml`, data: enc.encode(sh.xml) })),
  ];
  return zipStored(files);
}

export const XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

/** Theme O: the UTF-8 byte-order mark a right-to-left export's CSV starts with (so a spreadsheet reads Arabic as UTF-8). */
export const CSV_BOM = "\uFEFF";

/* ───────────────────────────── print / PDF page ───────────────────────────── */

/** HTML-escape every interpolated value (names, free text and figures alike). */
export function htmlText(v: ExportCell): string {
  return String(v ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

const PRINT_CSS = `*{box-sizing:border-box}html,body{margin:0;padding:0;background:#fff;color:#1a1f2b;font-size:11.5px;line-height:1.45;
font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}
.toolbar{position:sticky;top:0;display:flex;gap:12px;align-items:center;justify-content:space-between;padding:10px 18px;background:#f3f5f8;border-bottom:1px solid #d9dee6}
.toolbar button{font:inherit;padding:6px 14px;border:1px solid #0f5c5c;background:#0f5c5c;color:#fff;border-radius:6px;cursor:pointer}
.page{padding:18px 22px}h1{font-size:16px;margin:0 0 6px}h2{font-size:13.5px;margin:18px 0 6px}.notes{margin:0 0 12px;padding:0 0 0 16px;color:#4a5263}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #d9dee6;padding:4px 6px;text-align:left;vertical-align:top}
th{background:#f3f5f8;font-weight:600}td.num{text-align:right;font-variant-numeric:tabular-nums}
.foot{margin-top:10px;color:#6b7385;font-size:10.5px}@media print{.toolbar{display:none}.page{padding:0}}`;

/** A fresh CSP nonce for one print page (128 bits). */
export function printNonce(rand: (b: Uint8Array) => Uint8Array = (b) => crypto.getRandomValues(b)): string {
  return Array.from(rand(new Uint8Array(16)), (x) => x.toString(16).padStart(2, "0")).join("");
}

/** The standalone print page: escaped values, a nonce CSP as the FIRST head element, no inline handlers. */
export function printHtml(t: ExportTable, stampedAt: string, nonce: string = printNonce()): string {
  return printHtmlSections(t.title, [t], stampedAt, nonce, []);
}

function sectionHtml(t: ExportTable, heading: boolean, rtl = false): string {
  const head = t.headers.map((h) => `<th>${htmlText(h)}</th>`).join("");
  // Theme O: under a right-to-left page a figure is isolated left to right (`<bdi dir="ltr">`, as `ltrFigure` does on
  // screen, so "-1234.5" never prints as "1234.5-") and a text cell takes its own direction (`dir="auto"`, as the
  // screen's cells do). The default-language markup is unchanged.
  const body = t.rows.map((r) => `<tr>${r.map((v) => (typeof v === "number"
    ? (rtl ? `<td class="num"><bdi dir="ltr">${htmlText(v)}</bdi></td>` : `<td class="num">${htmlText(v)}</td>`)
    : (rtl ? `<td dir="auto">${htmlText(v)}</td>` : `<td>${htmlText(v)}</td>`))).join("")}</tr>`).join("\n");
  const notes = (t.notes ?? []).length ? `<ul class="notes">${(t.notes ?? []).map((n) => `<li>${htmlText(n)}</li>`).join("")}</ul>` : "";
  return `${heading ? `<h2>${htmlText(t.title)}</h2>` : ""}
${notes}
<table><thead><tr>${head}</tr></thead><tbody>
${body}
</tbody></table>
<div class="foot">${htmlText(t.rows.length)} rows</div>`;
}

/** Several tables on one print page (a dashboard): the same escaping, the same nonce CSP first. */
export function printHtmlSections(title: string, sections: ExportTable[], stampedAt: string,
                                  nonce: string = printNonce(), notes: string[] = []): string {
  const many = sections.length > 1;
  const top = notes.length ? `<ul class="notes">${notes.map((n) => `<li>${htmlText(n)}</li>`).join("")}</ul>` : "";
  // Theme O: only under a right-to-left UI language — `<html lang dir>`, start-aligned cells and isolated figures
  // (sectionHtml); else byte-identical.
  const rtl = sections.find((t) => t.rtl)?.rtl;
  const htmlOpen = rtl ? `<html lang="${htmlText(rtl.lang)}" dir="rtl">` : `<html lang="en">`;
  const rtlCss = rtl ? "th,td{text-align:start}td.num{text-align:end}" : "";
  return `<!DOCTYPE html>
${htmlOpen}<head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'nonce-${nonce}'; base-uri 'none'; form-action 'none'"/>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>${htmlText(title)} — Helix</title>
<style>${PRINT_CSS}${rtlCss}</style></head><body>
<div class="toolbar"><span>Print-optimised table. Use &ldquo;Print / Save as PDF&rdquo; and choose &ldquo;Save as PDF&rdquo; as the destination.</span>
<button type="button" id="helix-print">Print / Save as PDF</button></div>
<div class="page">
<h1>${htmlText(title)}</h1>
${top}
${sections.map((t) => sectionHtml(t, many, !!rtl)).join("\n")}
<div class="foot">Rendered ${htmlText(stampedAt)} &middot; the values shown on screen (masked where policy masks them); nothing recomputed.</div>
</div>
<script nonce="${nonce}">document.getElementById("helix-print").addEventListener("click",function(){window.print();});setTimeout(function(){try{window.print();}catch(e){}},350);</script>
</body></html>`;
}

/** A file name stamp, yyyymmdd. */
export function dayStamp(d: Date = new Date()): string {
  return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
}
