#!/usr/bin/env python3
"""
U5 lane f — JPEG / PNG tamper indicators in the E1 document integrity checks (helix-common ImageForensics).

SELF-CONTAINED: a private stack (config, counterparty, origination) on OS-assigned ports over its own temp
HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C `Stack` harness), with the built-in malware check. Every image
here is SYNTHETIC: built in pure Python (struct + zlib) — no photograph, no fixture file, no dependency. The analyser
is deterministic and byte-level (no model, no pixel decoding); every image finding is ADVISORY and non-blocking.

What is asserted:
  A. Clean JPEG and PNG: NO_FINDINGS, no IMG_ code, checks.tamper {coverage FULL, summary}; served and intact.
  B. Editor software (EXIF Software, PNG tEXt / iTXt Software, XMP CreatorTool, an XMP history softwareAgent, a
     Photoshop APP13 resource): IMG_EDITOR_SOFTWARE INFO, NOTED, NOTES_ONLY, served; a camera's firmware string, a
     listed name inside a longer word ("Canvas"), a non-editor CreatorTool / history agent / iTXt Software and an APP13
     that is not "Photoshop 3.0" raise nothing; the thumbnail's IFD1 Software never masks the main image's editor.
  C. Dates (each "nothing" case also reads both dates back): modified 3 days after capture is WARN (OPEN,
     FINDINGS_OPEN, still served); 2 hours after is nothing; 2 minutes before is WARN, 30 seconds before is nothing (the
     60-second allowance), and so is a zoned XMP pair 2 minutes apart (allowance 60 s, no dateZones); XMP's dates when
     EXIF has none (source XMP); one zoned and one zone-less date is nothing with dateZones MIXED (the zone tolerance
     both ways); PNG tIME 3 days after its eXIf capture is WARN, 10 hours before is nothing and 3 days before is WARN
     (toleranceHours 24); a zero date is in the summary, no finding.
  D. Data after the image end: 2048 undeclared bytes are WARN, non-blocking, never quarantined, the trailing text
     never quoted, served and intact; an MPF index, an XMP container directory, a motion photo's MicroVideoOffset, a
     Samsung SEF trailer (alone, after MPF images or after an XMP container's items), 512 zero bytes and (JPEG only) 512 FF bytes account for theirs;
     an MPF index that leaves extra bytes, a container length one byte short, a SEF directory one byte short (alone or
     after a container), a motion
     offset one byte short, 4097 zero bytes, a mixed 00 / FF tail, FF bytes after a PNG and a PNG with bytes after IEND
     are WARN.
  E. PNG structure: a CRC mismatch (13 bad chunks: count 13, 12 listed), IDAT not consecutive, PLTE after IDAT, a
     second IHDR, an unknown critical chunk are WARN; an unknown ancillary chunk is nothing (and is walked); a zTXt
     decompression bomb answers quickly, PARTIAL, textChunkTruncated, and six of them stop at the per-file budget
     (inflatedBytes 262144) within 10 s; an oversized summary is cut to the budget (summaryTruncated), and with a PDF
     in the image the map AS STORED (pdf and summaryTruncated included) stays under 1400.
  F. Malformed is never clean and never tampered (a JPEG with no end-of-image marker included): one INFO
     IMG_STRUCTURE_UNREADABLE, coverage INCOMPLETE, NOTES_ONLY, and no gpsPresent / personalFieldsPresent (an
     incomplete walk states no absence). A non-signature (the portal fixture's shape) stays NOT_APPLICABLE.
  G. Declared vs detected: a JPEG named .pdf is analysed as an image (no PDF_ code) with IMG_TYPE_MISMATCH INFO. A PNG
     whose bytes also carry the PDF magic (a chunk holding a PDF) is checked as both, whatever its declared type:
     PDF_TEXT_OVER_WHITEOUT and IMG_EMBEDDED_PDF WARN, non-blocking, FINDINGS_OPEN, tamper.pdf stated. Past the first
     1024 bytes (a PNG text chunk first, a JPEG comment, a motion-photo trailer) the PDF is checked only when the file
     is declared a PDF: as statement.pdf the same codes; as photo.png no PDF_ code. A declared PDF is read by
     PdfForensics whatever its header (PDFBox loads one leniently): a PNG chunk with an %FDF- header, and a PDF body
     with no header past byte 1024, read the same codes as statement.pdf, nothing as photo.png; a JPEG named .pdf holds
     no PDF structure and PDFBox reads no page of it, so no IMG_EMBEDDED_PDF and no tamper.pdf. Where PDFBox reads at
     least one page of the bytes the findings stand though PdfForensics sees no object: a headerless JavaScript-OpenAction PDF with NUL
     between its object tokens, and one numbered from 10000001, read PDF_ACTIVE_CONTENT WARN + IMG_EMBEDDED_PDF as
     statement.pdf (textMethod PDFBOX, no note), nothing as photo.png.
  H. Privacy and entities: GPS (its degrees in no decimal or DMS form), artist, body / lens serial, author never leave
     the file (the audit trail read, not assumed); an Author keyword is present even when its zTXt body does not
     inflate (PARTIAL, zTXt not inspected); an XMP DOCTYPE entity is never fetched (the canary's positive control
     counts a real fetch).
  I. Disposition reuses E1 unchanged: X-Actor, the uploader, a SYSTEM principal, a short reason; ACCEPT audited
     INTEGRITY_FINDING_ACCEPTED (HUMAN, the disposer); REJECT audited DOCUMENT_REJECTED_ON_INTEGRITY (HUMAN).
  J. The analyser runs from helix-common: the same codes on counterparty-service's own DMS.
  K. The PDF and text paths are unchanged.
  M. Quantisation tables: the standard (IJG-scaled Annex K) q 75 tables with an EXIF Make / Model are
     IMG_QUANT_TABLES_SOFTWARE INFO; with no EXIF device (no EXIF, or EXIF with Software / DateTime only) the summary
     states them and nothing is raised; camera-like
     tables read standard false with a sha256-8 per table, and so does a standard table 0 beside a camera-like table 1.
  N. The EXIF thumbnail: a 16x8 image with an 8x8 thumbnail is IMG_THUMBNAIL_MISMATCH INFO; a 16x8 thumbnail is
     nothing; an 8x16 thumbnail under Orientation 6 is nothing (the swap, the thumbnail read); an unparsable one is PARTIAL,
     notInspected THUMBNAIL.
  L. Nothing of record moved; shape: tamper < 1400, the whole checks map < 2000, every evidence < 4000. Every upload's
     report must have loaded (a missing report fails, so no "nothing raised" check can pass on an empty answer).

Run:  python3 scripts/e2e_image_forensics.py            (needs: mvn -DskipTests clean package)
      python3 scripts/e2e_image_forensics.py --selftest (offline: the builders' own invariants)
"""
import re
import base64
import hashlib
import json
import os
import struct
import sys
import time
import uuid
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

R = H.Results()
check = R.check

# ---------------------------------------------------------------- JPEG builders (SYNTHETIC)

SOI, EOI = b"\xff\xd8", b"\xff\xd9"


def seg(marker, data):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(data) + 2) + data


APP0 = seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
# Camera-like (non-standard) quantisation: every entry 2.
DQT_CAMERA = seg(0xDB, b"\x00" + bytes([2] * 64))
ZIGZAG = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14,
          21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60,
          61, 54, 47, 55, 62, 63]
# ITU-T T.81 Annex K tables K.1 / K.2, natural order (an independent copy of the analyser's constants).
K1 = [16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51,
      87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92, 49, 64, 78, 87, 103, 121, 120, 101,
      72, 92, 95, 98, 112, 100, 103, 99]
K2 = [17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99, 24, 26, 56, 99, 99, 99, 99, 99, 47, 66] + [99] * 38


def ijg(std, q):
    scale = 5000 // q if q < 50 else 200 - 2 * q
    return [max(1, min(255, (v * scale + 50) // 100)) for v in std]


def dqt_standard(q):
    """One DQT segment with table 0 (luminance) and table 1 (chrominance) at IJG quality q, stored in zig-zag order."""
    out = b""
    for tq, std in ((0, K1), (1, K2)):
        nat = ijg(std, q)
        out += bytes([tq]) + bytes(nat[ZIGZAG[i]] for i in range(64))
    return seg(0xDB, out)


def dqt_mixed(q):
    """Table 0 at IJG quality q, table 1 camera-like (every entry 2): only one of the two tables is standard."""
    nat = ijg(K1, q)
    return seg(0xDB, b"\x00" + bytes(nat[ZIGZAG[i]] for i in range(64)) + b"\x01" + bytes([2] * 64))


# One Huffman code per table (a single 1-bit code "0"): DC category 0 and AC end-of-block. One all-zero 8x8 block
# is then DC "0" + EOB "0", padded with 1-bits: the single entropy byte 0x3F.
DHT = seg(0xC4, b"\x00" + bytes([1] + [0] * 15) + b"\x00") + seg(0xC4, b"\x10" + bytes([1] + [0] * 15) + b"\x00")
SOS = seg(0xDA, b"\x01\x01\x00\x00\x3f\x00")
ENTROPY = b"\x3f"


def sof0(w=8, h=8):
    return seg(0xC0, struct.pack(">BHHB", 8, h, w, 1) + b"\x01\x11\x00")


def jpeg(app_segments=(), w=8, h=8, tail=b"", dqt=DQT_CAMERA):
    """A baseline JPEG; `app_segments` go after APP0, `tail` after EOI."""
    blocks = (w // 8) * (h // 8)
    data = b"".join([SOI, APP0, *app_segments, dqt, sof0(w, h), DHT, SOS])
    # each extra all-zero block: DC diff 0 ("0") + EOB ("0") = 2 bits; pack and pad with 1s
    bits = "00" * blocks
    bits += "1" * ((8 - len(bits) % 8) % 8)
    ent = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    ent = ent.replace(b"\xff", b"\xff\x00")
    return data + ent + EOI + tail


# ---- TIFF / EXIF

def asc(tag, s):
    b = (s.encode("latin-1") if isinstance(s, str) else s) + b"\x00"
    return (tag, 2, len(b), b)


def short(tag, v):
    return (tag, 3, 1, struct.pack(">H", v) + b"\x00\x00")


def long_(tag, v):
    return (tag, 4, 1, struct.pack(">I", v))


def rationals(tag, pairs):
    return (tag, 5, len(pairs), b"".join(struct.pack(">II", a, b) for a, b in pairs))


def _ifd(entries, start, nxt):
    entries = sorted(entries, key=lambda e: e[0])
    body = struct.pack(">H", len(entries))
    extra = b""
    data_at = start + 2 + 12 * len(entries) + 4
    for tag, typ, count, payload in entries:
        if len(payload) <= 4:
            body += struct.pack(">HHI", tag, typ, count) + payload.ljust(4, b"\x00")
        else:
            body += struct.pack(">HHII", tag, typ, count, data_at + len(extra))
            extra += payload + (b"\x00" if len(payload) % 2 else b"")
    return body + struct.pack(">I", nxt) + extra


def _ifd_size(entries):
    return len(_ifd(entries, 0, 0))


def tiff(ifd0=(), exif=(), gps=(), ifd1=(), thumb=b""):
    """A big-endian TIFF: IFD0 (+ an Exif IFD, a GPS IFD) and an optional IFD1 with a JPEG thumbnail."""
    ifd0 = list(ifd0)
    exif, gps, ifd1 = list(exif), list(gps), list(ifd1)
    if exif:
        ifd0.append(long_(0x8769, 0))
    if gps:
        ifd0.append(long_(0x8825, 0))
    at0 = 8
    size0 = _ifd_size(ifd0)
    at_exif = at0 + size0
    at_gps = at_exif + (_ifd_size(exif) if exif else 0)
    at1 = at_gps + (_ifd_size(gps) if gps else 0)
    ifd1_full = list(ifd1)
    if thumb:
        ifd1_full += [short(0x0103, 6), long_(0x0201, 0), long_(0x0202, len(thumb))]
    size1 = _ifd_size(ifd1_full) if ifd1_full else 0
    at_thumb = at1 + size1
    if thumb:
        ifd1_full = [e for e in ifd1_full if e[0] != 0x0201] + [long_(0x0201, at_thumb)]
    ifd0 = [e for e in ifd0 if e[0] not in (0x8769, 0x8825)]
    if exif:
        ifd0.append(long_(0x8769, at_exif))
    if gps:
        ifd0.append(long_(0x8825, at_gps))
    out = b"MM\x00\x2a" + struct.pack(">I", at0)
    out += _ifd(ifd0, at0, at1 if ifd1_full else 0)
    if exif:
        out += _ifd(exif, at_exif, 0)
    if gps:
        out += _ifd(gps, at_gps, 0)
    if ifd1_full:
        out += _ifd(ifd1_full, at1, 0)
    out += thumb
    return out


def exif_app1(**kw):
    return seg(0xE1, b"Exif\x00\x00" + tiff(**kw))


def xmp_app1(xml):
    return seg(0xE1, b"http://ns.adobe.com/xap/1.0/\x00" + xml.encode())


def xmp_packet(inner, ns=""):
    return ('<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
            f'{ns}>{inner}</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')


def camera_exif(software="Ver.1.00", dt_="2025:03:01 10:00:00", dto="2025:03:01 10:00:00", **extra):
    ifd0 = [asc(0x010F, "ExampleCam"), asc(0x0110, "Model X1")]
    if software is not None:
        ifd0.append(asc(0x0131, software))
    if dt_ is not None:
        ifd0.append(asc(0x0132, dt_))
    ifd0 += extra.pop("ifd0_extra", [])
    exif = [asc(0x9003, dto)] if dto is not None else []
    exif += extra.pop("exif_extra", [])
    return exif_app1(ifd0=ifd0, exif=exif, **extra)


def mpf_jpeg():
    """A JPEG with an APP2 MPF index whose second entry is a second JPEG appended after the first EOI."""
    second = jpeg()

    def build(second_off):
        hdr = b"MM\x00\x2a" + struct.pack(">I", 8)
        entries = [(0xB000, 7, 4, b"0100"), (0xB001, 4, 1, struct.pack(">I", 2)), (0xB002, 7, 32, b"\x00" * 32)]
        ifd_at = 8
        ifd_len = len(_ifd(entries, ifd_at, 0))
        values_at = ifd_at + 2 + 12 * 3 + 4
        mp_entries = struct.pack(">IIIHH", 0x030000, 0, 0, 0, 0) + struct.pack(">IIIHH", 0, len(second), second_off, 0, 0)
        entries[2] = (0xB002, 7, 32, mp_entries)
        tiff_ = hdr + _ifd(entries, ifd_at, 0)
        assert len(tiff_) == 8 + ifd_len and values_at  # same layout
        return seg(0xE2, b"MPF\x00" + tiff_)

    first = jpeg([build(0)])
    mm_pos = 2 + len(APP0) + 4 + 4
    first = jpeg([build(len(first) - mm_pos)])
    # patch the first entry's size
    return first + second, len(first), mm_pos


def sef_trailer(blocks, short=False):
    """A Samsung SEF trailer as exiftool's reader reads it: data blocks (u16 0, u16 type, u32 name length, name, data),
    then the directory SEFH, version, count, 12-byte entries (u16 0, u16 type, u32 offset back from SEFH, u32 size),
    then the directory's length (u32 LE) and SEFT. `short` makes the first entry's size one byte short."""
    region, pos = b"", []
    for typ, name, data in blocks:
        blk = struct.pack("<HHI", 0, typ, len(name)) + name + data
        pos.append((typ, len(region), len(blk)))
        region += blk
    entries = b""
    for i, (typ, off, size) in enumerate(pos):
        entries += struct.pack("<HHII", 0, typ, len(region) - off, size - (1 if short and i == 0 else 0))
    directory = b"SEFH" + struct.pack("<II", 101, len(blocks)) + entries
    return region + directory + struct.pack("<I", len(directory)) + b"SEFT"


SEF_BLOCKS = [(0x0A01, b"Image_UTC_Data", b"1709280000000"), (0x0A20, b"MCC_Data", b"404")]
NS_XMP = 'xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
NS_HIST = 'xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/" xmlns:stEvt="http://ns.adobe.com/xap/1.0/sType/ResourceEvent#"'


def history_xmp(agent):
    return xmp_packet(f'<xmpMM:History><rdf:Seq><rdf:li stEvt:action="saved" stEvt:softwareAgent="{agent}"/></rdf:Seq>'
                      '</xmpMM:History>', NS_HIST)


def xmp_dates(create, modify):
    return jpeg([xmp_app1(xmp_packet('', f'{NS_XMP} xmp:CreateDate="{create}" xmp:ModifyDate="{modify}"'))])


def bad_crc(c):
    return c[:-1] + bytes([c[-1] ^ 0x01])


TRAILER = (b"TRAILER-MARKER-SENTENCE appended after the end of the image. " * 40)[:2048]

# ---------------------------------------------------------------- PNG builders (SYNTHETIC)

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def chunk(t, d):
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)


IHDR = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
IDAT_DATA = zlib.compress(b"\x00" + b"\x10\x20\x30\xff")
IDAT = chunk(b"IDAT", IDAT_DATA)
IEND = chunk(b"IEND", b"")


def png(before=(), after=(), idat=None, tail=b""):
    return PNG_SIG + IHDR + b"".join(before) + (idat if idat is not None else IDAT) + b"".join(after) + IEND + tail


def text(k, v):
    return chunk(b"tEXt", k.encode("latin-1") + b"\x00" + v.encode("latin-1"))


def time_chunk(y, mo, d, h, mi, s):
    return chunk(b"tIME", struct.pack(">HBBBBB", y, mo, d, h, mi, s))


def exif_chunk(dto):
    return chunk(b"eXIf", tiff(ifd0=[asc(0x010F, "ExampleCam")], exif=[asc(0x9003, dto)]))


# The literal 69-byte "1x1 PNG" of e2e_scanned_ocr.py:64 (copied, not imported): its IDAT's CRC is wrong and the IEND
# that follows is cut (its length field is three bytes), so the walk reads a length of 73 and a chunk type that is not
# four letters and breaks before the CRCs are judged — malformed, not tampered.
SCANNED_OCR_PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
                   b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82")


# ---------------------------------------------------------------- PDF builders (copied from e2e_document_integrity)

def _obj(num, body):
    return f"{num} 0 obj\n".encode() + body + b"\nendobj\n"


def _stream(dict_extra, data):
    return f"<< {dict_extra} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream"


def pdf(objs, root=1, info=None, header=b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"):
    out = bytearray(header)
    offs = {}
    for num, body in objs:
        offs[num] = len(out)
        out += _obj(num, body)
    xref = len(out)
    size = max(offs) + 1
    out += f"xref\n0 {size}\n".encode() + b"0000000000 65535 f \n"
    for i in range(1, size):
        out += (f"{offs[i]:010d} 00000 n \n" if i in offs else "0000000000 65535 f \n").encode()
    tr = f"trailer\n<< /Size {size} /Root {root} 0 R" + (f" /Info {info} 0 R" if info else "") + " >>\n"
    out += tr.encode() + f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def page_objs(content):
    return [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"),
        (4, _stream("", content)),
        (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
    ]


def text_op(s, y=720):
    return f"BT /F1 12 Tf 72 {y} Td ({s}) Tj ET\n".encode()


def clean_pdf():
    objs = page_objs(text_op("Audited statement FY2025: revenue from operations INR 512 crore."))
    objs.append((6, b"<< /Producer (Microsoft Word) /Creator (Microsoft Word) /CreationDate (D:20250401100000Z) /ModDate (D:20250401100500Z) >>"))
    return pdf(objs, info=6)


def whiteout_pdf():
    content = (text_op("Debt service coverage ratio: 0.8x", 700)
               + b"1 1 1 rg 70 695 260 20 re f 0 0 0 rg\n" + text_op("Debt service coverage ratio: 1.8x", 700))
    objs = page_objs(content)
    objs.append((6, b"<< /Producer (Microsoft Word) /CreationDate (D:20250401100000Z) /ModDate (D:20250401100000Z) >>"))
    return pdf(objs, info=6)



def js_pdf(nums, sep):
    """Round 5: a headerless white-out PDF with a JavaScript OpenAction, its six objects numbered nums[0..5] and their
    'N G obj' headers separated by sep (NUL is PDF whitespace; PdfForensics' object pattern wants \\s and 1-7 digits)."""
    content = (text_op("Debt service coverage ratio: 0.8x", 700)
               + b"1 1 1 rg 70 695 260 20 re f 0 0 0 rg\n" + text_op("Debt service coverage ratio: 1.8x", 700))
    ren = lambda b: re.sub(rb"\b([1-5]) 0 R", lambda m: b"%d 0 R" % nums[int(m.group(1)) - 1], b)
    bodies = [ren(b) for _, b in page_objs(content)]
    bodies[0] = bodies[0].replace(b" >>", b" /OpenAction << /S /JavaScript /JS (app.alert(1)) >> >>", 1)
    bodies.append(b"<< /Producer (Microsoft Word) /CreationDate (D:20250401100000Z) /ModDate (D:20250401100000Z) >>")
    out, offs = bytearray(), []
    for n, b in zip(nums, bodies):
        offs.append(len(out))
        out += b"%d" % n + sep + b"0" + sep + b"obj\n" + b + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 1\n0000000000 65535 f \n%d 6\n" % nums[0]
    for o_ in offs:
        out += b"%010d 00000 n \n" % o_
    out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\n" % (nums[5] + 1, nums[0], nums[5])
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


# ---------------------------------------------------------------- fixtures

def fixtures(canary_base="http://127.0.0.1:9"):
    f = {}
    f["clean_jpeg"] = jpeg([camera_exif()])
    f["clean_png"] = png()
    f["editor_jpeg"] = jpeg([camera_exif(software="Adobe Photoshop 25.0 (Windows)")])
    f["editor_png"] = png(before=[text("Software", "GIMP 2.10")])
    f["firmware_jpeg"] = jpeg([camera_exif(software="Firmware 2.3.1")])
    f["canvas_jpeg"] = jpeg([camera_exif(software="Canvas Camera 2.1")])
    f["editor_thumb_jpeg"] = jpeg([camera_exif(software="Adobe Photoshop 25.0 (Windows)", ifd1=[asc(0x0131, "Ver.1.00")],
                                               thumb=jpeg())])
    f["after3d_jpeg"] = jpeg([camera_exif(dt_="2025:03:04 10:00:00", dto="2025:03:01 10:00:00")])
    f["after2h_jpeg"] = jpeg([camera_exif(dt_="2025:03:01 12:00:00", dto="2025:03:01 10:00:00")])
    f["before2m_jpeg"] = jpeg([camera_exif(dt_="2025:03:01 09:58:00", dto="2025:03:01 10:00:00")])
    f["before30s_jpeg"] = jpeg([camera_exif(dt_="2025:03:01 09:59:30", dto="2025:03:01 10:00:00")])
    f["after3d_png"] = png(before=[exif_chunk("2025:03:01 10:00:00"), time_chunk(2025, 3, 4, 10, 0, 0)])
    f["before10h_png"] = png(before=[exif_chunk("2025:03:01 10:00:00"), time_chunk(2025, 3, 1, 0, 0, 0)])
    f["zerodate_jpeg"] = jpeg([camera_exif(dt_="0000:00:00 00:00:00", dto="2025:03:01 10:00:00")])
    f["trailer_jpeg"] = jpeg([camera_exif()], tail=TRAILER)
    f["mpf_jpeg"] = mpf_jpeg()[0]
    container_tail = jpeg()
    f["container_jpeg"] = jpeg([xmp_app1(xmp_packet(
        '<Container:Directory><rdf:Seq><rdf:li rdf:parseType="Resource"><Container:Item Item:Mime="image/jpeg" '
        'Item:Semantic="Primary"/></rdf:li><rdf:li rdf:parseType="Resource"><Container:Item Item:Mime="image/jpeg" '
        f'Item:Semantic="GainMap" Item:Length="{len(container_tail)}"/></rdf:li></rdf:Seq></Container:Directory>',
        'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
        'xmlns:Item="http://ns.google.com/photos/1.0/container/item/"'))], tail=container_tail)
    f["padding_jpeg"] = jpeg([camera_exif()], tail=b"\x00" * 512)
    f["ff_padding_jpeg"] = jpeg([camera_exif()], tail=b"\xff" * 512)
    f["overlong_padding_jpeg"] = jpeg([camera_exif()], tail=b"\x00" * 4097)
    f["mixed_padding_jpeg"] = jpeg([camera_exif()], tail=b"\x00" * 256 + b"\xff" * 256)
    f["ff_padding_png"] = png(tail=b"\xff" * 64)
    f["mpf_extra_jpeg"] = mpf_jpeg()[0] + b"EXTRA-BYTES"
    f["container_short_jpeg"] = jpeg([xmp_app1(xmp_packet(
        '<Container:Directory><rdf:Seq><rdf:li rdf:parseType="Resource"><Container:Item Item:Mime="image/jpeg" '
        'Item:Semantic="Primary"/></rdf:li><rdf:li rdf:parseType="Resource"><Container:Item Item:Mime="image/jpeg" '
        f'Item:Semantic="GainMap" Item:Length="{len(container_tail) - 1}"/></rdf:li></rdf:Seq></Container:Directory>',
        'xmlns:Container="http://ns.google.com/photos/1.0/container/" '
        'xmlns:Item="http://ns.google.com/photos/1.0/container/item/"'))], tail=container_tail)
    f["trailer_png"] = png(tail=TRAILER[:300])
    # D. a Samsung SEF trailer, alone and after an MPF-declared image, and one whose lengths fall one byte short
    f["sef_jpeg"] = jpeg([camera_exif()], tail=sef_trailer(SEF_BLOCKS))
    f["mpf_sef_jpeg"] = mpf_jpeg()[0] + sef_trailer(SEF_BLOCKS)
    f["sef_short_jpeg"] = jpeg([camera_exif()], tail=sef_trailer(SEF_BLOCKS, short=True))
    # D. a motion photo: XMP GCamera:MicroVideoOffset equal to the bytes after EOI, and one byte short
    motion_tail = b"MP4-VIDEO-BODY " * 40
    motion_ns = 'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/" GCamera:MicroVideo="1" GCamera:MicroVideoOffset="%d"'
    f["motion_jpeg"] = jpeg([xmp_app1(xmp_packet('', motion_ns % len(motion_tail)))], tail=motion_tail)
    f["motion_short_jpeg"] = jpeg([xmp_app1(xmp_packet('', motion_ns % (len(motion_tail) - 1)))], tail=motion_tail)
    # B. editor signals other than the EXIF / tEXt Software
    f["creator_jpeg"] = jpeg([camera_exif(), xmp_app1(xmp_packet('', f'{NS_XMP} xmp:CreatorTool="Adobe Photoshop 25.0"'))])
    f["creator_none_jpeg"] = jpeg([camera_exif(), xmp_app1(xmp_packet('', f'{NS_XMP} xmp:CreatorTool="Pixel Camera 9.1"'))])
    f["history_jpeg"] = jpeg([camera_exif(), xmp_app1(history_xmp("GIMP 2.10"))])
    f["history_none_jpeg"] = jpeg([camera_exif(), xmp_app1(history_xmp("Pixel Camera 9.1"))])
    f["app13_jpeg"] = jpeg([camera_exif(), seg(0xED, b"Photoshop 3.0\x00" + b"8BIM")])
    f["app13_v2_jpeg"] = jpeg([camera_exif(), seg(0xED, b"Photoshop 2.0\x00" + b"8BIM")])
    itxt = lambda tool: chunk(b"iTXt", b"XML:com.adobe.xmp\x00\x00\x00\x00\x00"
                              + xmp_packet('', f'{NS_XMP} xmp:CreatorTool="{tool}"').encode())
    f["itxt_png"] = png(before=[itxt("GIMP 2.10")])
    f["itxt_none_png"] = png(before=[itxt("Scanner Utility 1.0")])
    # C. XMP dates when EXIF has none, and a pair with one zoned and one zone-less date
    f["xmp3d_jpeg"] = xmp_dates("2025-03-01T10:00:00", "2025-03-04T10:00:00")
    f["xmp2h_jpeg"] = xmp_dates("2025-03-01T10:00:00", "2025-03-01T12:00:00")
    f["xmp_mixed_jpeg"] = xmp_dates("2025-03-01T10:00:00", "2025-03-01T10:00:30+05:30")
    f["xmp_zoned_before_jpeg"] = xmp_dates("2025-03-01T10:00:00+05:30", "2025-03-01T09:58:00+05:30")
    f["before3d_png"] = png(before=[exif_chunk("2025:03:04 10:00:00"), time_chunk(2025, 3, 1, 10, 0, 0)])
    # E. order anomalies, the CRC evidence cap and the per-file inflate budget
    f["plte_after_png"] = png(after=[chunk(b"PLTE", b"\x00" * 3)])
    f["dup_ihdr_png"] = png(before=[IHDR])
    f["crc13_png"] = png(before=[bad_crc(text("Note%02d" % i, "x")) for i in range(13)])
    f["multi_ztxt_png"] = png(before=[chunk(b"zTXt", b"Source\x00\x00" + zlib.compress(b"\x00" * 70_000, 9)) for _ in range(6)])
    # F. scan data that runs to the end of the file (the final FF D9 removed)
    f["noeoi_jpeg"] = jpeg([camera_exif()])[:-2]
    # H. a personal keyword whose compressed body does not inflate
    f["author_bad_ztxt_png"] = png(before=[chunk(b"zTXt", b"Author\x00\x00" + b"not zlib")])
    bad = bytearray(png())
    idat_at = bad.index(b"IDAT") + 4
    bad[idat_at + 2] ^= 0x01
    f["crc_png"] = bytes(bad)
    f["idat_split_png"] = PNG_SIG + IHDR + chunk(b"IDAT", IDAT_DATA[:5]) + text("Source", "scanner") + chunk(b"IDAT", IDAT_DATA[5:]) + IEND
    f["critical_png"] = png(before=[chunk(b"QQQQ", b"x")])
    f["ancillary_png"] = png(before=[chunk(b"qqQq", b"x")])
    f["bomb_png"] = png(before=[chunk(b"zTXt", b"Source\x00\x00" + zlib.compress(b"\x00" * 10_000_000, 9))])
    f["malformed_png"] = SCANNED_OCR_PNG
    f["zero_png"] = PNG_SIG + b"\x00" * 64
    cut = jpeg([camera_exif()])
    f["cut_jpeg"] = cut[:2 + len(APP0) + 20]  # inside the APP1
    f["not_png"] = b"\x89PNG\r\n" + b"not an image, a text body follows"
    f["private_jpeg"] = jpeg([
        camera_exif(ifd0_extra=[asc(0x013B, "Example Person")],
                    exif_extra=[asc(0xA431, "SN-PRIVATE-123"), asc(0xA435, "LENS-SN-99")],
                    gps=[(0x0000, 1, 4, b"\x02\x03\x00\x00"), rationals(0x0002, [(37, 1), (41, 1), (23456, 1000)])]),
        xmp_app1(f'<?xpacket begin=""?><!DOCTYPE x [<!ENTITY e SYSTEM "{canary_base}/xxe">]><x:xmpmeta xmlns:x="adobe:ns:meta/">'
                 '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
                 'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:creator>&e; Example Creator</dc:creator>'
                 '</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')])
    f["private_png"] = png(before=[text("Author", "Example Author Name")])
    # G. a polyglot: a valid PNG whose ancillary chunk holds a doctored PDF (the %PDF- magic sits at byte 41)
    f["polyglot_png"] = png(before=[chunk(b"pdFx", whiteout_pdf())])
    # ...and with the PDF deeper than the first 1024 bytes: a PNG text chunk first, a JPEG comment, a motion trailer
    f["deep_pdf_png"] = png(before=[text("Comment", "x" * 1100), chunk(b"pdFx", whiteout_pdf())])
    f["deep_pdf_jpeg"] = jpeg([seg(0xFE, b"x" * 1100 + b"\n" + whiteout_pdf())])
    pdf_tail = whiteout_pdf()
    f["motion_pdf_jpeg"] = jpeg([seg(0xFE, b"y" * 1100), xmp_app1(xmp_packet('', motion_ns % len(pdf_tail)))], tail=pdf_tail)
    # round 4: a declared PDF needs no %PDF- header for PDFBox (it loads leniently) — an %FDF- header, and none
    w = whiteout_pdf()
    f["fdf_pdf_png"] = png(before=[chunk(b"pdFx", b"%FDF-1.4\n" + w.split(b"\n", 1)[1])])
    f["headless_pdf_png"] = png(before=[text("Comment", "x" * 1100), chunk(b"pdFx", w[w.index(b"1 0 obj"):])])
    # round 5: objects PdfForensics' pattern does not see (NUL separators; 8-digit numbers) that PDFBox still loads
    f["nul_js_png"] = png(before=[chunk(b"pdFx", js_pdf([1, 2, 3, 4, 5, 6], b"\x00"))])
    f["big_js_png"] = png(before=[chunk(b"pdFx", js_pdf(list(range(10000001, 10000007)), b" "))])
    # M. quantisation tables
    f["q75_device_jpeg"] = jpeg([camera_exif()], dqt=dqt_standard(75))
    f["q75_plain_jpeg"] = jpeg([exif_app1(ifd0=[asc(0x0131, "Ver.1.00"), asc(0x0132, "2025:03:01 10:00:00")])],
                               dqt=dqt_standard(75))
    f["q75_mixed_jpeg"] = jpeg([camera_exif()], dqt=dqt_mixed(75))
    # N. the EXIF thumbnail (the thumbnail is itself a JPEG inside IFD1)
    f["thumb_crop_jpeg"] = jpeg([camera_exif(thumb=jpeg(w=8, h=8))], w=16, h=8)
    f["thumb_same_jpeg"] = jpeg([camera_exif(thumb=jpeg(w=16, h=8))], w=16, h=8)
    f["thumb_rot_jpeg"] = jpeg([camera_exif(thumb=jpeg(w=8, h=16), ifd0_extra=[short(0x0112, 6)])], w=16, h=8)
    f["thumb_bad_jpeg"] = jpeg([camera_exif(thumb=b"\xff\xd8not a jpeg thumbnail")], w=16, h=8)
    f["container_sef_jpeg"] = f["container_jpeg"] + sef_trailer(SEF_BLOCKS)
    f["container_sef_short_jpeg"] = f["container_jpeg"] + sef_trailer(SEF_BLOCKS, short=True)
    # the size budget: many long text keywords, many chunk types and a long Software string
    f["budget_png"] = png(before=[text("Software", "S" * 400)]
                          + [text(("K%02d" % i) + "k" * 76, "v") for i in range(30)]
                          + [chunk(("q%sq" % (chr(97 + i // 26) + chr(97 + i % 26))).encode(), b"x") for i in range(30)])
    # ...and a polyglot of it (the pdFx chunk first, so %PDF- sits at byte 41 and the stored map also carries "pdf"),
    # tuned so that a cap measuring {coverage, summary} alone (the round-2 rule) stores exactly 1400 characters
    f["budget_pdf_png"] = png(before=[chunk(b"pdFx", whiteout_pdf()), text("Software", "S" * 400)]
                              + [text(("K%02d" % i) + "k" * 69, "v") for i in range(30)]
                              + [chunk(("q%sq" % (chr(97 + i // 26) + chr(97 + i % 26))).encode(), b"x") for i in range(30)])
    return f


# ---------------------------------------------------------------- HTTP helpers

def raw_get(base, path, actor="credit.ops"):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(base + path, method="GET")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001
        return 0, str(e).encode()


def dms_store(base, subject_type, subject_ref, filename, content, ctype, actor):
    return H.call(base, "POST", "/api/documents", {
        "subjectType": subject_type, "subjectRef": subject_ref, "filename": filename, "contentType": ctype,
        "contentBase64": base64.b64encode(content).decode()}, actor=actor)


def integrity(base, stored_id):
    return H.call(base, "GET", f"/api/documents/{stored_id}/integrity")[1] or {}


def codes(rep):
    return [f.get("code") for f in (rep.get("findings") or [])]


def img_codes(rep):
    return [c for c in codes(rep) if str(c).startswith("IMG_")]


def finding(rep, code):
    for f in rep.get("findings") or []:
        if f.get("code") == code:
            return f
    return None


def tamper(rep):
    return (rep.get("checks") or {}).get("tamper")


def summary(rep):
    t = tamper(rep)
    return (t or {}).get("summary") or {} if isinstance(t, dict) else {}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def compact(o):
    return json.dumps(o, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------- the suite

SHAPE = {"maxChecks": 0, "maxTamper": 0, "maxEvidence": 0}
STORED = []       # (base, stored id, bytes)
UPLOAD_ROWS = []  # upload answers (document rows)
REPORTS = []


class Ctx:
    def __init__(self, stack):
        self.orig = stack.url("origination")
        self.cpty = stack.url("counterparty")
        self.ref = None


def up(ctx, name, payload, filename, ctype):
    """Upload through the application-document upload (its answer is the document row with extractionMethod)."""
    st, doc = H.upload(ctx.orig, ctx.ref, filename, payload, content_type=ctype, declared="OTHER", actor="analyst.user")
    if st != 200:
        check(f"{name}: the upload is accepted", False, f"{st} {doc}")
        return {}, None
    UPLOAD_ROWS.append(doc)
    sid = doc.get("storedDocId")
    rep = integrity(ctx.orig, sid)
    STORED.append((ctx.orig, sid, payload))
    loaded(name, rep)
    shape(name, rep)
    return rep, sid


def loaded(name, rep):
    """A report that did not load (a 404, an error body, no tamper key) would make every 'nothing raised' check pass:
    it is a failure, recorded only when it happens."""
    if not (rep.get("status") and "tamper" in (rep.get("checks") or {})):
        check(f"{name}: the integrity report loaded with a tamper key", False, compact(rep)[:300])


def shape(name, rep):
    REPORTS.append(rep)
    checks = rep.get("checks") or {}
    t = checks.get("tamper")
    ok = len(compact(t)) < 1400 and len(compact(checks)) < 2000
    ev_ok = all(len(compact(f.get("evidence"))) < 4000 for f in rep.get("findings") or [])
    SHAPE["maxChecks"] = max(SHAPE["maxChecks"], len(compact(checks)))
    SHAPE["maxTamper"] = max(SHAPE["maxTamper"], len(compact(t)))
    for f in rep.get("findings") or []:
        SHAPE["maxEvidence"] = max(SHAPE["maxEvidence"], len(compact(f.get("evidence"))))
    check(f"{name}: shape — tamper < 1400, the whole checks map < 2000, every evidence < 4000 characters",
          ok and ev_ok, f"tamper {len(compact(t))} checks {len(compact(checks))}")


def served(ctx, sid, payload, base=None):
    base = base or ctx.orig
    s, body = raw_get(base, f"/api/documents/{sid}")
    _, v = H.call(base, "GET", f"/api/documents/{sid}/verify")
    return s == 200 and body == payload and (v or {}).get("intact") is True and (v or {}).get("sha256Expected") == sha(payload)


def main():
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    print("== e2e_image_forensics: U5 lane f — JPEG / PNG tamper indicators (advisory, deterministic) ==")
    canary = H.Canary()
    stack = H.Stack(["counterparty", "origination"], {}, "image-forensics")
    try:
        stack.start()
        run(stack, canary)
    except Exception as e:  # noqa: BLE001
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop()
        canary.stop()
    print(f"\n   largest measured: checks {SHAPE['maxChecks']} chars, tamper {SHAPE['maxTamper']}, evidence {SHAPE['maxEvidence']}")
    print(f"\n== e2e_image_forensics: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


def run(stack, canary):
    ctx = Ctx(stack)
    fx = fixtures(canary.base)
    cp = H.make_counterparty(stack, "Image Forensics Test Ltd", "U27100MH2016PLC" + uuid.uuid4().hex[:6].upper())
    st, app = H.call(ctx.orig, "POST", "/api/applications", {
        "counterpartyId": cp.get("id"), "counterpartyRef": cp.get("reference"), "counterpartyName": "Image Forensics Test Ltd",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 150_000_000,
        "currency": "INR", "tenorMonths": 48, "purpose": "working capital", "collateralType": "PROPERTY",
        "collateralValue": 120_000_000, "secured": True}, actor="rm.user")
    if st != 200:
        raise RuntimeError(f"create application: {st} {app}")
    ctx.ref = app["reference"]
    app_before = H.canon(H.call(ctx.orig, "GET", f"/api/applications/{ctx.ref}")[1])

    print("\n-- A. clean images --")
    for key, fn, ct, fmt in (("clean_jpeg", "site_photo.jpg", "image/jpeg", "JPEG"), ("clean_png", "site_photo.png", "image/png", "PNG")):
        rep, sid = up(ctx, key, fx[key], fn, ct)
        t = tamper(rep)
        s = summary(rep)
        check(f"{key}: NO_FINDINGS, no IMG_ code", rep.get("status") == "NO_FINDINGS" and not img_codes(rep), compact(rep)[:400])
        check(f"{key}: checks.tamper is {{coverage FULL, summary}} with the format and dimensions",
              isinstance(t, dict) and list(t.keys()) == ["coverage", "summary"] and t.get("coverage") == "FULL"
              and s.get("format") == fmt and s.get("width") is not None and s.get("height") is not None, compact(t)[:300])
        check(f"{key}: the scan reads NO_KNOWN_SIGNATURE (never clean)", rep.get("scanStatus") == "NO_KNOWN_SIGNATURE", str(rep.get("scanStatus")))
        check(f"{key}: served byte-identical and intact", served(ctx, sid, fx[key]))

    print("\n-- B. editor software --")
    rep, sid = up(ctx, "editor_jpeg", fx["editor_jpeg"], "valuation_photo.jpg", "image/jpeg")
    f = finding(rep, "IMG_EDITOR_SOFTWARE")
    check("EXIF Software 'Adobe Photoshop 25.0 (Windows)': IMG_EDITOR_SOFTWARE INFO, NOTED, report NOTES_ONLY",
          f is not None and f.get("severity") == "INFO" and f.get("status") == "NOTED" and rep.get("status") == "NOTES_ONLY",
          compact(rep)[:400])
    check("...the title quotes the list entry 'adobe photoshop', the evidence names the software",
          f is not None and "(adobe photoshop)" in str(f.get("title")) and "Adobe Photoshop" in str((f.get("evidence") or {}).get("software")),
          str(f))
    check("...and the image is served", served(ctx, sid, fx["editor_jpeg"]))
    rep, _ = up(ctx, "editor_png", fx["editor_png"], "plan.png", "image/png")
    f = finding(rep, "IMG_EDITOR_SOFTWARE")
    check("PNG tEXt Software 'GIMP 2.10': IMG_EDITOR_SOFTWARE INFO quoting 'gimp'",
          f is not None and f.get("severity") == "INFO" and "(gimp)" in str(f.get("title")), compact(rep)[:400])
    rep, _ = up(ctx, "firmware_jpeg", fx["firmware_jpeg"], "camera.jpg", "image/jpeg")
    check("a camera firmware Software 'Firmware 2.3.1' raises nothing", rep.get("status") == "NO_FINDINGS" and not img_codes(rep)
          and summary(rep).get("software") == "Firmware 2.3.1", compact(rep)[:300])
    rep, _ = up(ctx, "canvas_jpeg", fx["canvas_jpeg"], "canvas.jpg", "image/jpeg")
    check("Software 'Canvas Camera 2.1' raises nothing: the listed 'canva' inside a longer word is not that tool",
          not img_codes(rep) and summary(rep).get("software") == "Canvas Camera 2.1", compact(rep)[:300])
    rep, _ = up(ctx, "editor_thumb_jpeg", fx["editor_thumb_jpeg"], "editor_thumb.jpg", "image/jpeg")
    f = finding(rep, "IMG_EDITOR_SOFTWARE")
    check("IFD0 Software Photoshop with the thumbnail's IFD1 Software 'Ver.1.00': still IMG_EDITOR_SOFTWARE, the summary "
          "names the main image's software", f is not None and "Adobe Photoshop" in str(summary(rep).get("software")),
          compact(rep)[:400])

    for key, fn, ct, want in (("creator_jpeg", "creator.jpg", "image/jpeg", "photoshop"),
                              ("history_jpeg", "history.jpg", "image/jpeg", "gimp"),
                              ("app13_jpeg", "app13.jpg", "image/jpeg", "photoshop"),
                              ("itxt_png", "itxt.png", "image/png", "gimp")):
        rep, _ = up(ctx, key, fx[key], fn, ct)
        f = finding(rep, "IMG_EDITOR_SOFTWARE")
        check(f"{key}: the only editor signal (XMP CreatorTool / an xmpMM:History agent / an APP13 Photoshop 3.0 block / a "
              f"PNG iTXt XMP CreatorTool) gives IMG_EDITOR_SOFTWARE INFO naming {want}",
              f is not None and f.get("severity") == "INFO" and want in str(f.get("title")), compact(rep)[:400])
    for key, fn, ct in (("creator_none_jpeg", "creator2.jpg", "image/jpeg"), ("history_none_jpeg", "history2.jpg", "image/jpeg"),
                        ("app13_v2_jpeg", "app13v2.jpg", "image/jpeg"), ("itxt_none_png", "itxt2.png", "image/png")):
        rep, _ = up(ctx, key, fx[key], fn, ct)
        check(f"{key}: the same signal naming no editor (or a 'Photoshop 2.0' block) raises nothing",
              finding(rep, "IMG_EDITOR_SOFTWARE") is None and rep.get("status") == "NO_FINDINGS", compact(rep)[:300])

    print("\n-- C. dates --")
    rep, sid = up(ctx, "after3d_jpeg", fx["after3d_jpeg"], "stock_photo.jpg", "image/jpeg")
    f = finding(rep, "IMG_MODIFIED_AFTER_CAPTURE")
    ev = (f or {}).get("evidence") or {}
    check("DateTime 3 days after DateTimeOriginal: IMG_MODIFIED_AFTER_CAPTURE WARN, OPEN, report FINDINGS_OPEN",
          f is not None and f.get("severity") == "WARN" and f.get("status") == "OPEN" and rep.get("status") == "FINDINGS_OPEN",
          compact(rep)[:400])
    check("...evidence differenceHours 72, toleranceHours 24, source EXIF",
          ev.get("differenceHours") == 72 and ev.get("toleranceHours") == 24 and ev.get("source") == "EXIF", str(ev))
    check("...and it is still served (no image finding blocks)", served(ctx, sid, fx["after3d_jpeg"]) and f.get("blocking") is False)
    WARN_JPEG = (sid, f)
    rep, _ = up(ctx, "after2h_jpeg", fx["after2h_jpeg"], "stock_photo2.jpg", "image/jpeg")
    check("2 hours after: no finding (within the 24-hour tolerance), both dates read",
          not img_codes(rep) and summary(rep).get("captureDate") == "2025:03:01 10:00:00"
          and summary(rep).get("modifyDate") == "2025:03:01 12:00:00", compact(summary(rep)))
    rep, _ = up(ctx, "before2m_jpeg", fx["before2m_jpeg"], "stock_photo3.jpg", "image/jpeg")
    f = finding(rep, "IMG_MODIFIED_BEFORE_CAPTURE")
    check("DateTime 2 minutes before the original: IMG_MODIFIED_BEFORE_CAPTURE WARN (the 60-second allowance)",
          f is not None and f.get("severity") == "WARN" and (f.get("evidence") or {}).get("allowanceSeconds") == 60, compact(rep)[:400])
    rep, _ = up(ctx, "before30s_jpeg", fx["before30s_jpeg"], "stock_photo4.jpg", "image/jpeg")
    check("30 seconds before: no finding, both dates read",
          not img_codes(rep) and summary(rep).get("captureDate") == "2025:03:01 10:00:00"
          and summary(rep).get("modifyDate") == "2025:03:01 09:59:30", compact(summary(rep)))
    rep, _ = up(ctx, "after3d_png", fx["after3d_png"], "site.png", "image/png")
    f = finding(rep, "IMG_MODIFIED_AFTER_CAPTURE")
    check("PNG tIME 3 days after its eXIf capture: IMG_MODIFIED_AFTER_CAPTURE WARN",
          f is not None and f.get("severity") == "WARN", compact(rep)[:400])
    rep, _ = up(ctx, "before10h_png", fx["before10h_png"], "site2.png", "image/png")
    check("PNG tIME 10 hours BEFORE the capture: no finding (zone tolerance), both dates read",
          not img_codes(rep) and summary(rep).get("captureDate") == "2025:03:01 10:00:00"
          and summary(rep).get("modifyDate") == "2025-03-01T00:00:00Z", compact(summary(rep)))
    rep, _ = up(ctx, "zerodate_jpeg", fx["zerodate_jpeg"], "site3.jpg", "image/jpeg")
    check("a zero date '0000:00:00 00:00:00': no finding, and the date is in the summary as read",
          not img_codes(rep) and summary(rep).get("modifyDate") == "0000:00:00 00:00:00", compact(summary(rep)))

    rep, _ = up(ctx, "xmp3d_jpeg", fx["xmp3d_jpeg"], "xmp3d.jpg", "image/jpeg")
    f = finding(rep, "IMG_MODIFIED_AFTER_CAPTURE")
    check("no EXIF dates, XMP CreateDate / ModifyDate 3 days apart: IMG_MODIFIED_AFTER_CAPTURE WARN, source XMP",
          f is not None and f.get("severity") == "WARN" and (f.get("evidence") or {}).get("source") == "XMP", compact(rep)[:400])
    rep, _ = up(ctx, "xmp2h_jpeg", fx["xmp2h_jpeg"], "xmp2h.jpg", "image/jpeg")
    check("...2 hours apart: no finding, both XMP dates read", not img_codes(rep)
          and summary(rep).get("captureDate") == "2025-03-01T10:00:00" and summary(rep).get("modifyDate") == "2025-03-01T12:00:00",
          compact(summary(rep)))
    rep, _ = up(ctx, "xmp_mixed_jpeg", fx["xmp_mixed_jpeg"], "xmpmixed.jpg", "image/jpeg")
    check("a zone-less XMP CreateDate and a +05:30 ModifyDate 30 s later: no finding (two clocks: the zone tolerance both "
          "ways), dateZones MIXED in the summary", not img_codes(rep) and summary(rep).get("dateZones") == "MIXED",
          compact(rep)[:400])
    rep, _ = up(ctx, "xmp_zoned_before_jpeg", fx["xmp_zoned_before_jpeg"], "xmpzoned.jpg", "image/jpeg")
    f = finding(rep, "IMG_MODIFIED_BEFORE_CAPTURE")
    check("both XMP dates at +05:30, the modification 2 minutes before the capture: IMG_MODIFIED_BEFORE_CAPTURE WARN, source "
          "XMP, the 60-second allowance, no dateZones", f is not None and (f.get("evidence") or {}).get("source") == "XMP"
          and (f.get("evidence") or {}).get("allowanceSeconds") == 60 and "dateZones" not in summary(rep), compact(rep)[:400])
    rep, _ = up(ctx, "before3d_png", fx["before3d_png"], "before3d.png", "image/png")
    f = finding(rep, "IMG_MODIFIED_BEFORE_CAPTURE")
    check("PNG tIME 3 days BEFORE its eXIf capture: IMG_MODIFIED_BEFORE_CAPTURE WARN, toleranceHours 24",
          f is not None and f.get("severity") == "WARN" and (f.get("evidence") or {}).get("toleranceHours") == 24, compact(rep)[:400])

    print("\n-- D. data after the image end --")
    rep, sid = up(ctx, "trailer_jpeg", fx["trailer_jpeg"], "inspection.jpg", "image/jpeg")
    f = finding(rep, "IMG_DATA_AFTER_END")
    ev = (f or {}).get("evidence") or {}
    check("2048 undeclared bytes after EOI: IMG_DATA_AFTER_END WARN, trailingBytes 2048, startsWithHex of 16 hex characters",
          f is not None and f.get("severity") == "WARN" and ev.get("trailingBytes") == 2048
          and len(str(ev.get("startsWithHex"))) == 16 and ev.get("declaredBy") is None, compact(rep)[:500])
    check("...the trailing bytes' text is never quoted (in the evidence or anywhere in the report)",
          "TRAILER-MARKER" not in compact(rep), "")
    check("...non-blocking, the report FINDINGS_OPEN (never QUARANTINED), served and intact",
          f is not None and f.get("blocking") is False and rep.get("status") == "FINDINGS_OPEN"
          and served(ctx, sid, fx["trailer_jpeg"]), str(rep.get("status")))
    rep, _ = up(ctx, "mpf_jpeg", fx["mpf_jpeg"], "multi.jpg", "image/jpeg")
    s = summary(rep)
    check("an MPF index covering a second JPEG: no finding, mpfImages 2, trailerDeclaredBy MPF",
          not img_codes(rep) and s.get("mpfImages") == 2 and s.get("trailerDeclaredBy") == "MPF", compact(s))
    rep, _ = up(ctx, "container_jpeg", fx["container_jpeg"], "gainmap.jpg", "image/jpeg")
    s = summary(rep)
    check("an XMP Container:Directory whose item length equals the trailer: no finding, trailerDeclaredBy XMP_CONTAINER",
          not img_codes(rep) and s.get("trailerDeclaredBy") == "XMP_CONTAINER", compact(s))
    rep, _ = up(ctx, "padding_jpeg", fx["padding_jpeg"], "padded.jpg", "image/jpeg")
    check("512 zero bytes after EOI: no finding (padding)", not img_codes(rep)
          and summary(rep).get("trailerDeclaredBy") == "PADDING", compact(summary(rep)))
    for key, why in (("mpf_extra_jpeg", "an MPF index that does not cover the extra bytes after its second image"),
                     ("container_short_jpeg", "an XMP Container item length one byte short of the trailer"),
                     ("overlong_padding_jpeg", "4097 zero bytes (over the 4096-byte padding limit)"),
                     ("mixed_padding_jpeg", "a tail of 256 zero bytes then 256 FF bytes")):
        rep, _ = up(ctx, key, fx[key], key + ".jpg", "image/jpeg")
        f = finding(rep, "IMG_DATA_AFTER_END")
        check(f"{why}: IMG_DATA_AFTER_END WARN, nothing declares it", f is not None and f.get("severity") == "WARN"
              and summary(rep).get("trailerDeclaredBy") is None, compact(rep)[:400])
    rep, _ = up(ctx, "ff_padding_jpeg", fx["ff_padding_jpeg"], "ffpad.jpg", "image/jpeg")
    check("512 FF bytes after a JPEG's EOI: padding, no finding", not img_codes(rep)
          and summary(rep).get("trailerDeclaredBy") == "PADDING", compact(summary(rep)))
    rep, _ = up(ctx, "ff_padding_png", fx["ff_padding_png"], "ffpad.png", "image/png")
    check("64 FF bytes after a PNG's IEND: IMG_DATA_AFTER_END WARN (FF padding is a JPEG convention only)",
          (finding(rep, "IMG_DATA_AFTER_END") or {}).get("severity") == "WARN", compact(rep)[:300])
    rep, _ = up(ctx, "trailer_png", fx["trailer_png"], "trailer.png", "image/png")
    f = finding(rep, "IMG_DATA_AFTER_END")
    check("a PNG with bytes after IEND: IMG_DATA_AFTER_END WARN", f is not None and f.get("severity") == "WARN"
          and (f.get("evidence") or {}).get("trailingBytes") == 300, compact(rep)[:300])

    for key, want in (("sef_jpeg", "SAMSUNG_SEF"), ("mpf_sef_jpeg", "MPF+SAMSUNG_SEF"), ("motion_jpeg", "MOTION_PHOTO"),
                      ("container_sef_jpeg", "XMP_CONTAINER+SAMSUNG_SEF")):
        rep, _ = up(ctx, key, fx[key], key + ".jpg", "image/jpeg")
        check(f"{key}: the file's own trailer declaration accounts for the bytes after EOI — no finding, trailerDeclaredBy {want}",
              not img_codes(rep) and summary(rep).get("trailerDeclaredBy") == want, compact(summary(rep))[:300])
    for key, why in (("sef_short_jpeg", "a Samsung SEF directory whose first block is one byte short of the trailer"),
                     ("motion_short_jpeg", "a MicroVideoOffset one byte short of the bytes after EOI"),
                     ("container_sef_short_jpeg", "an XMP container then a Samsung SEF directory one byte short")):
        rep, _ = up(ctx, key, fx[key], key + ".jpg", "image/jpeg")
        f = finding(rep, "IMG_DATA_AFTER_END")
        check(f"{why}: IMG_DATA_AFTER_END WARN, nothing declares it", f is not None and f.get("severity") == "WARN"
              and summary(rep).get("trailerDeclaredBy") is None, compact(rep)[:400])

    print("\n-- E. PNG structure --")
    rep, _ = up(ctx, "crc_png", fx["crc_png"], "crc.png", "image/png")
    f = finding(rep, "IMG_CHUNK_CRC_MISMATCH")
    ev = (f or {}).get("evidence") or {}
    check("one flipped byte inside IDAT: IMG_CHUNK_CRC_MISMATCH WARN, chunk IDAT, stored != computed",
          f is not None and f.get("severity") == "WARN" and ev.get("chunk") == "IDAT"
          and ev.get("storedCrc") != ev.get("computedCrc") and len(str(ev.get("storedCrc"))) == 8, compact(rep)[:400])
    rep, _ = up(ctx, "idat_split_png", fx["idat_split_png"], "split.png", "image/png")
    f = finding(rep, "IMG_STRUCTURE_ANOMALY")
    check("IDAT, tEXt, IDAT: IMG_STRUCTURE_ANOMALY with IDAT_NOT_CONSECUTIVE",
          f is not None and "IDAT_NOT_CONSECUTIVE" in ((f.get("evidence") or {}).get("anomalies") or []), compact(rep)[:400])
    rep, _ = up(ctx, "critical_png", fx["critical_png"], "critical.png", "image/png")
    f = finding(rep, "IMG_STRUCTURE_ANOMALY")
    check("an unknown critical chunk QQQQ: UNKNOWN_CRITICAL_CHUNK:QQQQ",
          f is not None and "UNKNOWN_CRITICAL_CHUNK:QQQQ" in ((f.get("evidence") or {}).get("anomalies") or []), compact(rep)[:400])
    rep, _ = up(ctx, "ancillary_png", fx["ancillary_png"], "ancillary.png", "image/png")
    check("an unknown ancillary chunk qqQq: no finding, the chunk walked (format PNG, coverage FULL, qqQq counted)",
          not img_codes(rep) and summary(rep).get("format") == "PNG" and (tamper(rep) or {}).get("coverage") == "FULL"
          and (summary(rep).get("chunks") or {}).get("qqQq") == 1, compact(summary(rep))[:300])
    t0 = time.time()
    rep, _ = up(ctx, "bomb_png", fx["bomb_png"], "bomb.png", "image/png")
    took = time.time() - t0
    check("a zTXt of 10 MB of zeros: answered within 10 s, coverage PARTIAL, textChunkTruncated true",
          took < 10 and (tamper(rep) or {}).get("coverage") == "PARTIAL" and summary(rep).get("textChunkTruncated") is True,
          f"{took:.1f}s {compact(tamper(rep))[:300]}")
    rep, _ = up(ctx, "budget_png", fx["budget_png"], "budget.png", "image/png")
    t = tamper(rep)
    check("many long keywords, chunk types and a long Software: summaryTruncated true, tamper still < 1400, the format and "
          "the Software kept cut to 160 characters", summary(rep).get("summaryTruncated") is True and len(compact(t)) < 1400
          and summary(rep).get("format") == "PNG" and summary(rep).get("software") == "S" * 160, compact(t)[:300])
    rep, _ = up(ctx, "budget_pdf_png", fx["budget_pdf_png"], "budget_pdf.png", "image/png")
    t = tamper(rep) or {}
    print(f"   budget_pdf_png: stored tamper map {len(compact(t))} characters")
    check("the same budget with a PDF in the image: the map AS STORED (pdf and summaryTruncated included) is under 1400",
          len(compact(t)) < 1400 and isinstance(t.get("pdf"), dict) and summary(rep).get("summaryTruncated") is True,
          f"{len(compact(t))} {compact(t)[:200]}")

    for key, anomaly in (("plte_after_png", "PLTE_AFTER_IDAT"), ("dup_ihdr_png", "DUPLICATE_IHDR")):
        rep, _ = up(ctx, key, fx[key], key + ".png", "image/png")
        f = finding(rep, "IMG_STRUCTURE_ANOMALY")
        check(f"{key}: IMG_STRUCTURE_ANOMALY with {anomaly}",
              f is not None and anomaly in ((f.get("evidence") or {}).get("anomalies") or []), compact(rep)[:400])
    rep, _ = up(ctx, "crc13_png", fx["crc13_png"], "crc13.png", "image/png")
    ev = (finding(rep, "IMG_CHUNK_CRC_MISMATCH") or {}).get("evidence") or {}
    check("13 chunks with wrong CRCs: mismatches 13, the evidence lists the first 12",
          ev.get("mismatches") == 13 and len(ev.get("chunks") or []) == 12, compact(ev)[:300])
    t0 = time.time()
    rep, _ = up(ctx, "multi_ztxt_png", fx["multi_ztxt_png"], "multi_ztxt.png", "image/png")
    took = time.time() - t0
    check("six zTXt chunks of 70 000 zeros: PARTIAL, textChunkTruncated, within 10 s, and inflatedBytes exactly the per-file "
          "budget 262144 (never 6 x 65536)", took < 10 and (tamper(rep) or {}).get("coverage") == "PARTIAL"
          and summary(rep).get("textChunkTruncated") is True and summary(rep).get("inflatedBytes") == 262_144,
          f"{took:.1f}s {compact(summary(rep))[:300]}")

    print("\n-- F. malformed is never clean, and never tampered --")
    for key, fn in (("malformed_png", "ocr.png"), ("zero_png", "zero.png"), ("cut_jpeg", "cut.jpg"), ("noeoi_jpeg", "noeoi.jpg")):
        ct = "image/jpeg" if fn.endswith(".jpg") else "image/png"
        rep, sid = up(ctx, key, fx[key], fn, ct)
        f = finding(rep, "IMG_STRUCTURE_UNREADABLE")
        check(f"{key}: exactly one finding, IMG_STRUCTURE_UNREADABLE INFO NOTED, coverage INCOMPLETE, report NOTES_ONLY",
              codes(rep) == ["IMG_STRUCTURE_UNREADABLE"] and f.get("severity") == "INFO" and f.get("status") == "NOTED"
              and (tamper(rep) or {}).get("coverage") == "INCOMPLETE" and rep.get("status") == "NOTES_ONLY",
              compact(rep)[:400])
        check(f"{key}: an incomplete walk states no gpsPresent / personalFieldsPresent (no absence it did not read)",
              "gpsPresent" not in summary(rep) and "personalFieldsPresent" not in summary(rep), compact(summary(rep)))
        check(f"{key}: served", served(ctx, sid, fx[key]))
    rep, _ = up(ctx, "not_png", fx["not_png"], "portal.png", "image/png")
    check("'\\x89PNG\\r\\n' + text (not the 8-byte signature): checks.tamper is the NOT_APPLICABLE string, no IMG_ finding",
          isinstance(tamper(rep), str) and tamper(rep).startswith("NOT_APPLICABLE") and "JPEG and PNG" in tamper(rep)
          and not img_codes(rep), str(tamper(rep)))

    print("\n-- G. declared vs detected --")
    rep, sid = up(ctx, "jpeg_as_pdf", fx["clean_jpeg"], "statement.pdf", "application/pdf")
    f = finding(rep, "IMG_TYPE_MISMATCH")
    ev = (f or {}).get("evidence") or {}
    check("a JPEG uploaded as statement.pdf / application/pdf: analysed as an image (format JPEG), no PDF_ code",
          summary(rep).get("format") == "JPEG" and not [c for c in codes(rep) if str(c).startswith("PDF_")], compact(rep)[:400])
    check("...IMG_TYPE_MISMATCH INFO, detected JPEG, declaredContentType application/pdf",
          f is not None and f.get("severity") == "INFO" and ev.get("detected") == "JPEG"
          and ev.get("declaredContentType") == "application/pdf", str(f))
    check("...and no PDF structure in it: no IMG_EMBEDDED_PDF and no tamper.pdf (PdfForensics found no object, no header)",
          finding(rep, "IMG_EMBEDDED_PDF") is None and "pdf" not in (tamper(rep) or {}), compact(rep)[:400])
    rep, _ = up(ctx, "png_as_jpg", fx["clean_png"], "photo.jpg", "image/jpeg")
    check("a PNG as photo.jpg / image/jpeg: IMG_TYPE_MISMATCH INFO", finding(rep, "IMG_TYPE_MISMATCH") is not None, str(codes(rep)))
    check("the polyglot fixture carries the PDF magic inside the first 1024 bytes (at byte 41)",
          fx["polyglot_png"].find(b"%PDF-") == 41, str(fx["polyglot_png"].find(b"%PDF-")))
    for name, fn, ct in (("polyglot_as_pdf", "statement.pdf", "application/pdf"), ("polyglot_as_png", "photo.png", "image/png")):
        rep, _ = up(ctx, name, fx["polyglot_png"], fn, ct)
        fe = finding(rep, "IMG_EMBEDDED_PDF") or {}
        check(f"{name}: a PNG carrying a white-out PDF is also checked as a PDF — PDF_TEXT_OVER_WHITEOUT WARN and "
              "IMG_EMBEDDED_PDF WARN, report FINDINGS_OPEN, the tamper map states the PDF's coverage, nothing blocking",
              (finding(rep, "PDF_TEXT_OVER_WHITEOUT") or {}).get("severity") == "WARN" and fe.get("severity") == "WARN"
              and fe.get("blocking") is False and rep.get("status") == "FINDINGS_OPEN"
              and summary(rep).get("format") == "PNG" and isinstance((tamper(rep) or {}).get("pdf"), dict), compact(rep)[:500])
    for key in ("deep_pdf_png", "deep_pdf_jpeg", "motion_pdf_jpeg"):
        at = fx[key].find(b"%PDF-")
        check(f"{key}: the PDF magic sits past the first 1024 bytes (at byte {at})", at > 1024, str(at))
        rep, _ = up(ctx, key + "_as_pdf", fx[key], "statement.pdf", "application/pdf")
        fe = finding(rep, "IMG_EMBEDDED_PDF") or {}
        check(f"{key} as statement.pdf: declared a PDF, the PDF anywhere in it is checked — PDF_TEXT_OVER_WHITEOUT WARN and "
              "IMG_EMBEDDED_PDF WARN (not blocking), FINDINGS_OPEN, tamper.pdf stated",
              (finding(rep, "PDF_TEXT_OVER_WHITEOUT") or {}).get("severity") == "WARN" and fe.get("severity") == "WARN"
              and fe.get("blocking") is False and rep.get("status") == "FINDINGS_OPEN"
              and isinstance((tamper(rep) or {}).get("pdf"), dict), compact(rep)[:500])
    for key in ("deep_pdf_png",):
        rep, _ = up(ctx, key + "_as_png", fx[key], "photo.png", "image/png")
        check(f"{key} as photo.png: not declared a PDF and no magic in the first 1024 bytes — no PDF_ code, no "
              "IMG_EMBEDDED_PDF, no tamper.pdf", not [c for c in codes(rep) if str(c).startswith("PDF_")]
              and finding(rep, "IMG_EMBEDDED_PDF") is None and "pdf" not in (tamper(rep) or {}), compact(rep)[:400])
    check("fdf_pdf_png holds no %PDF- and its %FDF- header sits at byte 41",
          b"%PDF-" not in fx["fdf_pdf_png"] and fx["fdf_pdf_png"].find(b"%FDF-") == 41, str(fx["fdf_pdf_png"].find(b"%FDF-")))
    at = fx["headless_pdf_png"].find(b"1 0 obj")
    check(f"headless_pdf_png holds no %PDF- / %FDF- header and its PDF body starts past the first 1024 bytes (at byte {at})",
          b"%PDF-" not in fx["headless_pdf_png"] and b"%FDF-" not in fx["headless_pdf_png"] and at > 1024, str(at))
    for key in ("fdf_pdf_png", "headless_pdf_png"):
        rep, _ = up(ctx, key + "_as_pdf", fx[key], "statement.pdf", "application/pdf")
        row = UPLOAD_ROWS[-1] if UPLOAD_ROWS else {}
        fe = finding(rep, "IMG_EMBEDDED_PDF") or {}
        print(f"   premise {key} as statement.pdf: origination extractionMethod {row.get('extractionMethod')}, "
              f"text holds the DSCR line: {'Debt service coverage ratio' in str(row.get('extractedText') or '')}; "
              f"integrity textMethod {rep.get('textMethod')}, textNote {rep.get('textNote')}")
        check(f"{key} as statement.pdf: declared a PDF with PDF structure and no %PDF- header — PDF_TEXT_OVER_WHITEOUT "
              "WARN and IMG_EMBEDDED_PDF WARN (not blocking), FINDINGS_OPEN, tamper.pdf stated",
              (finding(rep, "PDF_TEXT_OVER_WHITEOUT") or {}).get("severity") == "WARN" and fe.get("severity") == "WARN"
              and fe.get("blocking") is False and rep.get("status") == "FINDINGS_OPEN"
              and isinstance((tamper(rep) or {}).get("pdf"), dict), compact(rep)[:500])
        rep, _ = up(ctx, key + "_as_png", fx[key], "photo.png", "image/png")
        check(f"{key} as photo.png: not declared a PDF and no %PDF- in the first 1024 bytes — no PDF_ code, no "
              "IMG_EMBEDDED_PDF, no tamper.pdf", not [c for c in codes(rep) if str(c).startswith("PDF_")]
              and finding(rep, "IMG_EMBEDDED_PDF") is None and "pdf" not in (tamper(rep) or {}), compact(rep)[:400])
    obj_port = re.compile(rb"(?<![0-9])(\d{1,7})\s+(\d{1,5})\s+obj\b")
    for key in ("nul_js_png", "big_js_png"):
        b = fx[key]
        check(f"{key} holds no %PDF- / %FDF- header, its PDF body sits at byte 41, and PdfForensics' object pattern "
              "(ported) finds no object in it", b"%PDF-" not in b and b"%FDF-" not in b
              and b.find(b"obj\n<< /Type /Catalog") - len(b"1\x000\x00" if key == "nul_js_png" else b"10000001 0 ") == 41
              and not obj_port.findall(b), str((b.find(b"obj\n<< /Type /Catalog"), len(obj_port.findall(b)))))
        rep, _ = up(ctx, key + "_as_pdf", b, "statement.pdf", "application/pdf")
        row = UPLOAD_ROWS[-1] if UPLOAD_ROWS else {}
        fe = finding(rep, "IMG_EMBEDDED_PDF") or {}
        print(f"   premise {key} as statement.pdf: origination extractionMethod {row.get('extractionMethod')}, "
              f"text holds the DSCR line: {'Debt service coverage ratio' in str(row.get('extractedText') or '')}; "
              f"integrity textMethod {rep.get('textMethod')}, textNote {rep.get('textNote')}")
        check(f"{key} as statement.pdf: PDFBox reads it, so PdfForensics' raw-byte findings stand — PDF_ACTIVE_CONTENT WARN "
              "and IMG_EMBEDDED_PDF WARN (not blocking), FINDINGS_OPEN, tamper.pdf stated, textMethod PDFBOX with no textNote",
              (finding(rep, "PDF_ACTIVE_CONTENT") or {}).get("severity") == "WARN" and fe.get("severity") == "WARN"
              and fe.get("blocking") is False and rep.get("status") == "FINDINGS_OPEN"
              and isinstance((tamper(rep) or {}).get("pdf"), dict) and rep.get("textMethod") == "PDFBOX"
              and not rep.get("textNote"), compact(rep)[:500])
        rep, _ = up(ctx, key + "_as_png", b, "photo.png", "image/png")
        check(f"{key} as photo.png: no PDF_ code, no IMG_EMBEDDED_PDF, no tamper.pdf",
              not [c for c in codes(rep) if str(c).startswith("PDF_")]
              and finding(rep, "IMG_EMBEDDED_PDF") is None and "pdf" not in (tamper(rep) or {}), compact(rep)[:400])
    rep, _ = up(ctx, "png_octet", fx["clean_png"], "upload", "application/octet-stream")
    check("a PNG as application/octet-stream with no extension: no mismatch, analysed as a PNG",
          not img_codes(rep) and summary(rep).get("format") == "PNG", compact(rep)[:300])

    print("\n-- H. privacy and entities --")
    before = canary.count("/xxe")
    rep, sid = up(ctx, "private_jpeg", fx["private_jpeg"], "private.jpg", "image/jpeg")
    rep2, sid_png = up(ctx, "private_png", fx["private_png"], "private.png", "image/png")
    blob = compact(rep) + compact(rep2)
    ev_all = H.audit(stack, "origination", "StoredDocument", str(sid)) + H.audit(stack, "origination", "StoredDocument", str(sid_png))
    blob += compact(ev_all)
    check("the audit trail of both documents was read (at least one DOCUMENT_INTEGRITY_CHECKED each)",
          sum(1 for e in ev_all if e.get("eventType") == "DOCUMENT_INTEGRITY_CHECKED") >= 2,
          str([e.get("eventType") for e in ev_all]))
    hits = canary.count("/selfcheck")
    raw_get(canary.base, "/selfcheck", actor=None)
    check("the canary counts a fetch (positive control)", canary.count("/selfcheck") == hits + 1, "")
    check("the XMP DOCTYPE entity was never resolved: nothing fetched from the canary", canary.count("/xxe") == before,
          f"{before} -> {canary.count('/xxe')}")
    for secret in ("Example Person", "SN-PRIVATE-123", "LENS-SN-99", "Example Author Name", "Example Creator",
                   "23456", "37.6898", "23.456", "41'23"):
        check(f"'{secret}' appears in neither the report nor the audit detail", secret not in blob, "")
    s = summary(rep)
    check("summary.gpsPresent true and personalFieldsPresent names the tags, never their values",
          s.get("gpsPresent") is True and "Artist" in (s.get("personalFieldsPresent") or [])
          and "BodySerialNumber" in (s.get("personalFieldsPresent") or [])
          and "LensSerialNumber" in (s.get("personalFieldsPresent") or [])
          and "XMP dc:creator" in (s.get("personalFieldsPresent") or []), compact(s))
    check("the PNG names Author as present", "Author" in (summary(rep2).get("personalFieldsPresent") or []), compact(summary(rep2)))
    rep3, _ = up(ctx, "author_bad_ztxt_png", fx["author_bad_ztxt_png"], "author_bad.png", "image/png")
    s3 = summary(rep3)
    check("a zTXt 'Author' whose body is not zlib: PARTIAL, zTXt not inspected, Author still named as present",
          (tamper(rep3) or {}).get("coverage") == "PARTIAL" and "zTXt" in (s3.get("notInspected") or [])
          and "Author" in (s3.get("personalFieldsPresent") or []), compact(s3))

    print("\n-- I. disposition (E1, unchanged) --")
    sid, f = WARN_JPEG
    path = f"/api/documents/integrity/findings/{f['id']}/disposition"
    s, b = H.call(ctx.orig, "POST", path, {"decision": "ACCEPT", "reason": "camera clock reset"}, actor=None)
    check("no X-Actor: 400", s == 400, f"{s} {b}")
    s, b = H.call(ctx.orig, "POST", path, {"decision": "ACCEPT", "reason": "camera clock reset"}, actor="analyst.user")
    check("the uploader: 403 naming the uploader", s == 403 and "uploader" in json.dumps(b), f"{s} {b}")
    s, b = H.call(ctx.orig, "POST", path, {"decision": "ACCEPT", "reason": "camera clock reset"}, actor="system.origination")
    check("system.origination: 403", s == 403, f"{s} {b}")
    s, b = H.call(ctx.orig, "POST", path, {"decision": "ACCEPT", "reason": "ok"}, actor="credit.ops")
    check("a reason under 5 characters: 400", s == 400, f"{s} {b}")
    s, b = H.call(ctx.orig, "POST", path, {"decision": "ACCEPT", "reason": "the valuer re-saved the photo the day after"},
                  actor="credit.ops")
    rep = integrity(ctx.orig, sid)
    check("credit.ops ACCEPT with a reason: finding ACCEPTED, report REVIEWED, served",
          s == 200 and (finding(rep, "IMG_MODIFIED_AFTER_CAPTURE") or {}).get("status") == "ACCEPTED"
          and rep.get("status") == "REVIEWED" and served(ctx, sid, fx["after3d_jpeg"]), f"{s} {compact(rep)[:300]}")
    rep, sid2 = up(ctx, "reject_jpeg", fx["trailer_jpeg"], "inspection2.jpg", "image/jpeg")
    f2 = finding(rep, "IMG_DATA_AFTER_END")
    s, b = H.call(ctx.orig, "POST", f"/api/documents/integrity/findings/{f2['id']}/disposition",
                  {"decision": "REJECT_DOCUMENT", "reason": "the photo carries an undeclared payload"}, actor="credit.ops")
    check("REJECT_DOCUMENT on a second image: REJECTED", s == 200 and (b or {}).get("status") == "REJECTED", f"{s} {b}")
    st_, body = raw_get(ctx.orig, f"/api/documents/{sid2}")
    _, v = H.call(ctx.orig, "GET", f"/api/documents/{sid2}/verify")
    check("...the download is refused 409 DOCUMENT_REJECTED, /verify intact",
          st_ == 409 and b"DOCUMENT_REJECTED" in body and (v or {}).get("intact") is True, f"{st_} {body[:160]}")
    ev = H.audit(stack, "origination", "StoredDocument", str(sid))
    chk = [e for e in ev if e.get("eventType") == "DOCUMENT_INTEGRITY_CHECKED"]
    check("DOCUMENT_INTEGRITY_CHECKED (SYSTEM) lists the IMG_ code",
          chk and chk[0].get("actorType") == "SYSTEM"
          and "IMG_MODIFIED_AFTER_CAPTURE" in ((chk[0].get("detail") or {}).get("findings") or []), compact(chk)[:400])
    acc = [e for e in ev if e.get("eventType") == "INTEGRITY_FINDING_ACCEPTED"]
    check("...the ACCEPT is audited INTEGRITY_FINDING_ACCEPTED, HUMAN, by credit.ops",
          bool(acc) and all(e.get("actorType") == "HUMAN" and e.get("actor") == "credit.ops" for e in acc),
          str([(e.get("eventType"), e.get("actorType"), e.get("actor")) for e in ev]))
    ev2 = H.audit(stack, "origination", "StoredDocument", str(sid2))
    rj = [e for e in ev2 if e.get("eventType") == "DOCUMENT_REJECTED_ON_INTEGRITY"]
    check("...the REJECT_DOCUMENT is audited DOCUMENT_REJECTED_ON_INTEGRITY, HUMAN, by credit.ops",
          bool(rj) and all(e.get("actorType") == "HUMAN" and e.get("actor") == "credit.ops" for e in rj),
          str([(e.get("eventType"), e.get("actorType"), e.get("actor")) for e in ev2]))

    print("\n-- J. every service: the analyser runs from helix-common --")
    st, cdoc = dms_store(ctx.cpty, "Counterparty", cp.get("reference"), "kyc_photo.jpg", fx["after3d_jpeg"], "image/jpeg", "rm.user")
    crep = integrity(ctx.cpty, (cdoc or {}).get("id"))
    shape("counterparty after3d_jpeg", crep)
    check("counterparty-service's own DMS: the same IMG_MODIFIED_AFTER_CAPTURE WARN",
          st == 200 and img_codes(crep) == ["IMG_MODIFIED_AFTER_CAPTURE"] and crep.get("status") == "FINDINGS_OPEN", compact(crep)[:400])
    STORED.append((ctx.cpty, (cdoc or {}).get("id"), fx["after3d_jpeg"]))

    print("\n-- K. the PDF and text paths are unchanged --")
    rep, _ = up(ctx, "clean_pdf", clean_pdf(), "audited.pdf", "application/pdf")
    t = tamper(rep)
    check("a clean PDF: no finding, coverage FULL, a summary with no format key",
          not codes(rep) and isinstance(t, dict) and t.get("coverage") == "FULL" and "format" not in (t.get("summary") or {}),
          compact(rep)[:400])
    rep, _ = up(ctx, "whiteout_pdf", whiteout_pdf(), "ratios.pdf", "application/pdf")
    check("a white-out PDF still reads PDF_TEXT_OVER_WHITEOUT WARN",
          (finding(rep, "PDF_TEXT_OVER_WHITEOUT") or {}).get("severity") == "WARN", str(codes(rep)))
    rep, _ = up(ctx, "text", b"Board resolution of 1 April 2025\n", "resolution.txt", "text/plain")
    check("a .txt reads the new NOT_APPLICABLE wording",
          isinstance(tamper(rep), str) and tamper(rep) == "NOT_APPLICABLE — the tamper indicators read PDF, JPEG and PNG structure; this is text/plain",
          str(tamper(rep)))

    print("\n-- M. quantisation tables --")
    rep, _ = up(ctx, "q75_device_jpeg", fx["q75_device_jpeg"], "site_q75.jpg", "image/jpeg")
    fd = finding(rep, "IMG_QUANT_TABLES_SOFTWARE") or {}
    qt = summary(rep).get("quantTables") or {}
    check("standard q 75 tables with an EXIF Make / Model: IMG_QUANT_TABLES_SOFTWARE INFO, NOTED, NOTES_ONLY",
          fd.get("severity") == "INFO" and fd.get("status") == "NOTED" and fd.get("category") == "TAMPER"
          and not fd.get("blocking") and rep.get("status") == "NOTES_ONLY"
          and (fd.get("evidence") or {}).get("estimatedQuality") == 75
          and (fd.get("evidence") or {}).get("make") == "ExampleCam", compact(rep)[:500])
    check("...the summary states standard true, estimated quality 75", qt == {"standard": True, "estimatedQuality": 75}, compact(qt))
    rep, _ = up(ctx, "q75_plain_jpeg", fx["q75_plain_jpeg"], "plain_q75.jpg", "image/jpeg")
    check("the same tables with EXIF present but no Make / Model (Software and DateTime only): nothing raised, the summary "
          "still states them",
          not img_codes(rep) and rep.get("status") == "NO_FINDINGS"
          and (summary(rep).get("quantTables") or {}) == {"standard": True, "estimatedQuality": 75}, compact(rep)[:400])
    rep, _ = up(ctx, "q75_mixed_jpeg", fx["q75_mixed_jpeg"], "mixed_tables.jpg", "image/jpeg")
    qt = summary(rep).get("quantTables") or {}
    check("a standard table 0 with a camera-like table 1: standard false (every table must match), nothing raised",
          qt.get("standard") is False and set((qt.get("tables") or {}).keys()) == {"0", "1"} and not img_codes(rep), compact(qt))
    rep, _ = up(ctx, "camera_tables", fx["clean_jpeg"], "camera_tables.jpg", "image/jpeg")
    qt = summary(rep).get("quantTables") or {}
    want = hashlib.sha256(b"".join(struct.pack(">H", 2) for _ in range(64))).hexdigest()[:8]
    check("camera-like tables: standard false with a sha256-8 per table, nothing raised",
          qt.get("standard") is False and qt.get("tables") == {"0": want} and not img_codes(rep), compact(qt))

    print("\n-- N. the EXIF thumbnail --")
    rep, _ = up(ctx, "thumb_crop_jpeg", fx["thumb_crop_jpeg"], "cropped.jpg", "image/jpeg")
    fd = finding(rep, "IMG_THUMBNAIL_MISMATCH") or {}
    ev = fd.get("evidence") or {}
    check("a 16x8 image with an 8x8 thumbnail: IMG_THUMBNAIL_MISMATCH INFO, NOTED, with both sizes",
          fd.get("severity") == "INFO" and fd.get("status") == "NOTED" and not fd.get("blocking")
          and (ev.get("mainWidth"), ev.get("mainHeight"), ev.get("thumbWidth"), ev.get("thumbHeight")) == (16, 8, 8, 8),
          compact(rep)[:500])
    rep, _ = up(ctx, "thumb_same_jpeg", fx["thumb_same_jpeg"], "uncropped.jpg", "image/jpeg")
    check("a 16x8 image with a 16x8 thumbnail: nothing, the thumbnail's size in the summary",
          not img_codes(rep) and summary(rep).get("thumbnail") == {"width": 16, "height": 8}
          and tamper(rep).get("coverage") == "FULL", compact(rep)[:400])
    rep, _ = up(ctx, "thumb_rot_jpeg", fx["thumb_rot_jpeg"], "rotated.jpg", "image/jpeg")
    check("an 8x16 thumbnail under Orientation 6: nothing (the swap is allowed), the thumbnail read, coverage FULL",
          not img_codes(rep) and summary(rep).get("thumbnail") == {"width": 8, "height": 16}
          and (tamper(rep) or {}).get("coverage") == "FULL", compact(rep)[:400])
    rep, _ = up(ctx, "thumb_bad_jpeg", fx["thumb_bad_jpeg"], "badthumb.jpg", "image/jpeg")
    check("an unparsable thumbnail: PARTIAL, notInspected THUMBNAIL, no finding",
          tamper(rep).get("coverage") == "PARTIAL" and "THUMBNAIL" in (summary(rep).get("notInspected") or [])
          and not img_codes(rep), compact(tamper(rep))[:400])

    print("\n-- L. nothing of record moved --")
    check("the application of record is byte-identical", H.canon(H.call(ctx.orig, "GET", f"/api/applications/{ctx.ref}")[1]) == app_before)
    rejected = {sid2}
    intact = all((H.call(b, "GET", f"/api/documents/{i}/verify")[1] or {}).get("intact") is True for b, i, _ in STORED)
    check(f"every stored image is intact ({len(STORED)} documents)", intact)
    servable = all(served(ctx, i, p, base=b) for b, i, p in STORED if i not in rejected)
    check("every image not rejected is served byte-identical", servable)
    rows = [d for d in UPLOAD_ROWS if d]
    check(f"no document row's extraction method is QUARANTINED ({len(rows)} rows checked, at least 4)",
          len(rows) >= 4 and all(d.get("extractionMethod") != "QUARANTINED" for d in rows),
          str([d.get("extractionMethod") for d in rows][:10]))
    check("no integrity report is QUARANTINED and no image finding is blocking",
          all(r.get("status") != "QUARANTINED" for r in REPORTS)
          and all(not f.get("blocking") for r in REPORTS for f in r.get("findings") or []), "")


# ---------------------------------------------------------------- offline self-test

def selftest():
    ok = True

    def t(name, cond):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + name)
        ok = ok and cond

    fx = fixtures()

    def png_ok(b):
        pos = 8
        while pos < len(b):
            ln = struct.unpack(">I", b[pos:pos + 4])[0]
            typ, data = b[pos + 4:pos + 8], b[pos + 8:pos + 8 + ln]
            crc = struct.unpack(">I", b[pos + 8 + ln:pos + 12 + ln])[0]
            if crc != zlib.crc32(typ + data) & 0xFFFFFFFF:
                return False
            pos += 12 + ln
            if typ == b"IEND":
                return True
        return False

    def jpeg_segments_ok(b):
        pos = 2
        while pos < len(b):
            m = b[pos + 1]
            if m == 0xDA:
                return True
            ln = struct.unpack(">H", b[pos + 2:pos + 4])[0]
            if pos + 2 + ln > len(b):
                return False
            pos += 2 + ln
        return False

    t("the clean PNG's every CRC is valid", png_ok(fx["clean_png"]))
    t("the CRC fixture's IDAT CRC is NOT valid", not png_ok(fx["crc_png"]))
    for k in ("clean_jpeg", "editor_jpeg", "trailer_jpeg", "mpf_jpeg", "private_jpeg", "container_jpeg"):
        t(f"{k}: every segment length fits", jpeg_segments_ok(fx[k]))
    t("the 69-byte literal is 69 bytes", len(SCANNED_OCR_PNG) == 69)
    mpf, first_len, mm = mpf_jpeg()
    second_off = struct.unpack(">I", mpf[mm + 8 + 2 + 36 + 4 + 16 + 8: mm + 8 + 2 + 36 + 4 + 16 + 12])[0]
    t("the MPF second entry points at the second SOI", mpf[mm + second_off: mm + second_off + 2] == SOI and mm + second_off == first_len)
    t("the trailer sentence is 2048 bytes", len(TRAILER) == 2048)

    def thumb_at(b):
        """Follow APP1 -> TIFF -> IFD0's next-IFD -> IFD1's 0x0201 offset; return the 4 bytes there."""
        a = b.index(b"Exif\x00\x00") + 6
        tf = b[a:]
        ifd0 = struct.unpack(">I", tf[4:8])[0]
        n0 = struct.unpack(">H", tf[ifd0:ifd0 + 2])[0]
        ifd1 = struct.unpack(">I", tf[ifd0 + 2 + 12 * n0: ifd0 + 6 + 12 * n0])[0]
        n1 = struct.unpack(">H", tf[ifd1:ifd1 + 2])[0]
        for i in range(n1):
            e = tf[ifd1 + 2 + 12 * i: ifd1 + 14 + 12 * i]
            if struct.unpack(">H", e[:2])[0] == 0x0201:
                off = struct.unpack(">I", e[8:12])[0]
                return tf[off:off + 4]
        return None
    for k in ("thumb_crop_jpeg", "thumb_same_jpeg", "thumb_rot_jpeg", "editor_thumb_jpeg"):
        t(f"{k}: IFD1's JPEGInterchangeFormat points at the thumbnail's SOI", thumb_at(fx[k]) == b"\xff\xd8\xff\xe0")
    t("thumb_bad_jpeg: IFD1 points at its unparsable thumbnail", thumb_at(fx["thumb_bad_jpeg"]) == b"\xff\xd8no")
    t("firmware and clean differ (distinct bytes)", fx["firmware_jpeg"] != fx["clean_jpeg"])
    t("IJG q 50 is Annex K itself", ijg(K1, 50) == K1 and ijg(K2, 50) == K2)
    t("IJG q 100 is all ones", ijg(K1, 100) == [1] * 64)
    t("the zig-zag order is a permutation of 0..63", sorted(ZIGZAG) == list(range(64)))
    for k in ("q75_device_jpeg", "q75_plain_jpeg", "q75_mixed_jpeg", "thumb_crop_jpeg", "thumb_same_jpeg", "thumb_rot_jpeg",
              "thumb_bad_jpeg", "editor_thumb_jpeg", "canvas_jpeg", "mpf_extra_jpeg", "container_short_jpeg"):
        t(f"{k}: every segment length fits", jpeg_segments_ok(fx[k]))
    for k in ("sef_jpeg", "mpf_sef_jpeg", "sef_short_jpeg", "motion_jpeg", "creator_jpeg", "history_jpeg", "app13_jpeg",
              "xmp3d_jpeg", "xmp_mixed_jpeg"):
        t(f"{k}: every segment length fits", jpeg_segments_ok(fx[k]))
    for k in ("plte_after_png", "dup_ihdr_png", "multi_ztxt_png", "itxt_png", "before3d_png", "author_bad_ztxt_png"):
        t(f"{k}: every chunk's CRC is valid", png_ok(fx[k]))
    t("crc13_png: thirteen chunks carry a wrong CRC", not png_ok(fx["crc13_png"]))
    st = sef_trailer(SEF_BLOCKS)
    dlen = struct.unpack("<I", st[-8:-4])[0]
    t("the SEF trailer ends with the directory length and SEFT, the directory starts SEFH",
      st.endswith(b"SEFT") and st[-8 - dlen:-8 - dlen + 4] == b"SEFH")
    d0 = len(st) - 8 - dlen
    blocks = sorted((d0 - struct.unpack("<I", st[d0 + 12 + 12 * i + 4:d0 + 12 + 12 * i + 8])[0],
                     struct.unpack("<I", st[d0 + 12 + 12 * i + 8:d0 + 12 + 12 * i + 12])[0]) for i in range(len(SEF_BLOCKS)))
    at = 0
    for pos, size in blocks:
        at = at + size if pos == at else -1
    t("...its blocks tile the bytes before the directory exactly", at == d0)
    t("noeoi_jpeg: the final FF D9 is gone", not fx["noeoi_jpeg"].endswith(b"\xff\xd9"))
    try:
        from PIL import Image  # optional: a reference decoder, never a dependency of the suite
        import io
        for k in ("clean_jpeg", "clean_png", "q75_device_jpeg", "q75_mixed_jpeg", "thumb_crop_jpeg", "budget_png",
                  "sef_jpeg", "motion_jpeg", "creator_jpeg", "plte_after_png"):
            Image.open(io.BytesIO(fx[k])).load()
        im = Image.open(io.BytesIO(fx["q75_plain_jpeg"]))
        t("Pillow reads the q 75 tables back as table 0 and 1", set(im.quantization) == {0, 1})
        t("...with the IJG q 75 values in natural order",
          list(im.quantization[0]) == ijg(K1, 75) and list(im.quantization[1]) == ijg(K2, 75))
        print("NOTE the reference decoder (Pillow) opens the clean fixtures")
    except ImportError:
        print("NOTE Pillow not installed: the reference-decoder check did not run")
    except Exception as e:  # noqa: BLE001
        t(f"the reference decoder opens the clean fixtures ({e})", False)
    return 0 if ok else 1


if __name__ == "__main__":
    main()
