"""The screen's figures and identifiers (spec §4, ADR-0048 sections 3 and 9).

The forms credit papers in the bank's markets write an amount in, and the
ordinary phrases that share a shape with an amount or an identifier and must
stay. Every name and value in these fixtures is invented.
"""
from __future__ import annotations

import gc
import re
import time

import pytest

from cam.common import logredact
from cam.services.document.knowledge import screen
from cam.services.document.knowledge.screen import KINDS, PLACEHOLDERS, NameIndex

NAME, IDENTIFIER, FIGURE = (PLACEHOLDERS[k] for k in ("name", "identifier", "figure"))
NOBODY = NameIndex([], [])


def _screen(text: str) -> str:
    return screen.screen_text(text, "x", NOBODY)[0]


def _kinds(text: str) -> list[str]:
    return [r["kind"] for r in screen.screen_text(text, "x", NOBODY)[1]]


# ================================================= the interface with the names
def test_the_patterns_are_priority_kind_and_a_matcher_with_finditer():
    text = "- AED 5m, | Revenue (INR Cr) | 1,234 | and test.person@example.com."
    seen = 0
    for priority, kind, matcher in screen._PATTERNS:
        assert isinstance(priority, int) and kind in KINDS
        for found in matcher.finditer(text):
            assert 0 <= found.start() < found.end() <= len(text)
            assert found.span() == (found.start(), found.end())
            assert found.group() == text[found.start():found.end()]
            seen += 1
        # a window, as a compiled pattern takes one
        for found in matcher.finditer(text, 2, 9):
            assert 2 <= found.start() < found.end() <= len(text)
    assert seen >= 4


# ====================================== VS-3: unit headers, in words, compounds
@pytest.mark.parametrize("text, expected", [
    # a header in brackets that names the currency, then the figure on the line
    ("- Net sales (Rs. in lakhs): 12,345 last year.", f"- Net sales {FIGURE} last year."),
    ("- Net sales (Rs. in lakh) 12,345", f"- Net sales {FIGURE}"),
    ("- Net sales (Rs in lakhs): 12,345", f"- Net sales {FIGURE}"),
    ("- Net sales (Rs. lakh): 12,345", f"- Net sales {FIGURE}"),
    ("- Net sales (INR in lakh): 12,345", f"- Net sales {FIGURE}"),
    ("- Net sales (Rs. In Lakhs): 12,345", f"- Net sales {FIGURE}"),
    ("- Debt (Amount in ₹ crore): 120", f"- Debt {FIGURE}"),
    ("- Debt (in AED million): 410.2", f"- Debt {FIGURE}"),
    ("- Debt (Amt. in Rs. Lacs) 45.5", f"- Debt {FIGURE}"),
    ("- EPS (Rs.) 12.50 in FY25", f"- EPS {FIGURE} in FY25"),
    ("- Book value per share (₹) 245.60", f"- Book value per share {FIGURE}"),
    # a code, then a unit, then the figure
    ("- Revenue INR Cr 1,234", f"- Revenue {FIGURE}"),
    ("- Revenue INR cr 1,234", f"- Revenue {FIGURE}"),
    ("- Revenue USD mn 12.5", f"- Revenue {FIGURE}"),
    ("- Revenue AED mn 12.5", f"- Revenue {FIGURE}"),
    ("- Revenue Rs. Cr. 1,234", f"- Revenue {FIGURE}"),
    ("- Net sales Rs. in lakhs 12,345", f"- Net sales {FIGURE}"),
    # compound scales, and the Indian "/-"
    ("- A limit of Rs. 2 crore 50 lakh", f"- A limit of {FIGURE}"),
    ("- A limit of INR 1 crore and 25 lakh", f"- A limit of {FIGURE}"),
    ("- Turnover of Rs 1.2 lakh crore", f"- Turnover of {FIGURE}"),
    ("- A limit of Rs.50.00 Lacs/-", f"- A limit of {FIGURE}"),
    ("- A limit of Rs. 5,00,00,000/- only", f"- A limit of {FIGURE} only"),
    ("- A facility of USD 12.5mm", f"- A facility of {FIGURE}"),
    ("- A facility of $12.5MM", f"- A facility of {FIGURE}"),
    # a negative in brackets, either way round
    ("- A loss of INR (12.3) Cr", f"- A loss of {FIGURE}"),
    ("- A loss of Rs.(4.56) crore", f"- A loss of {FIGURE}"),
    ("- A loss of (12.3) AED mn", f"- A loss of {FIGURE}"),
    ("- A loss of 12.3 AED mn", f"- A loss of {FIGURE}"),
    ("- A loss of -₹12.3 crore", f"- A loss of {FIGURE}"),
    # an amount in words with its currency word, before or after, with "Only"
    ("- A limit of Rupees Five Crore Only.", f"- A limit of {FIGURE}."),
    ("- A limit of Rupees Twenty Five Lakhs Only", f"- A limit of {FIGURE}"),
    ("- A limit of Rupees five crore", f"- A limit of {FIGURE}"),
    ("- A limit of Dirhams Ten Million Only", f"- A limit of {FIGURE}"),
    ("- A limit of US Dollars Two Million", f"- A limit of {FIGURE}"),
    ("- A limit of Saudi Riyals Fifty Million", f"- A limit of {FIGURE}"),
    ("- A limit of Qatari Riyals One Hundred Million Only", f"- A limit of {FIGURE}"),
    ("- A limit of two million US dollars", f"- A limit of {FIGURE}"),
    ("- A limit of five million AED", f"- A limit of {FIGURE}"),
    ("- A limit of Rupees Five Hundred Only", f"- A limit of {FIGURE}"),
    ("- A limit of 5 million US dollars", f"- A limit of {FIGURE}"),
    ("- A limit of US dollars 5 million", f"- A limit of {FIGURE}"),
    # scales chained in words, a decimal point, a fraction
    ("- A limit of Rs. Two crore fifty lakh", f"- A limit of {FIGURE}"),
    ("- A limit of AED Two million five hundred thousand", f"- A limit of {FIGURE}"),
    ("- Revenue of twelve point five million dirhams", f"- Revenue of {FIGURE}"),
    ("- Revenue of a quarter of a billion dollars", f"- Revenue of {FIGURE}"),
    ("- Revenue of twenty-five million dirhams", f"- Revenue of {FIGURE}"),
    ("- Rs. 5,00,00,000/- (Rupees Five Crore Only)", f"- {FIGURE} ({FIGURE})"),
])
def test_indian_and_gulf_amount_forms_are_figures(text, expected):
    assert _screen(text) == expected


# ================================ VS-3 and VS-18: a table row with its unit header
@pytest.mark.parametrize("text, expected", [
    ("| Net worth (Rs. Cr.) | 410.25 | 455.10 |",
     f"| Net worth (Rs. Cr.) | {FIGURE} | {FIGURE} |"),
    ("| Net worth (Rs Cr) | 410.25 | 455.10 |", f"| Net worth (Rs Cr) | {FIGURE} | {FIGURE} |"),
    ("| Debt (Rs. lakh) | 980 | 1,040 |", f"| Debt (Rs. lakh) | {FIGURE} | {FIGURE} |"),
    ("| Sales (₹ in crore) | 2,345 | 2,610 |", f"| Sales (₹ in crore) | {FIGURE} | {FIGURE} |"),
    ("| Sales (₹ cr) | 2,345 | 2,610 |", f"| Sales (₹ cr) | {FIGURE} | {FIGURE} |"),
    ("| Capex (Amount in ₹ crore) | 120 | 95 |",
     f"| Capex (Amount in ₹ crore) | {FIGURE} | {FIGURE} |"),
    ("| Revenue (AED '000) | 410,250 | 455,900 |",
     f"| Revenue (AED '000) | {FIGURE} | {FIGURE} |"),
    ("| Revenue (in AED million) | 410.2 | n.a. | 455.9 |",
     f"| Revenue (in AED million) | {FIGURE} | n.a. | {FIGURE} |"),
    ("| Revenue (INR Cr) | 1,234.5 | 1,456.7 |", f"| Revenue (INR Cr) | {FIGURE} | {FIGURE} |"),
    ("| EBITDA (USD mn) | 45.2 | 51.8 |", f"| EBITDA (USD mn) | {FIGURE} | {FIGURE} |"),
    # a bracketed negative is one cell, not a closing bracket left behind
    ("| PAT (INR Cr) | (12.5) | 8.4 |", f"| PAT (INR Cr) | {FIGURE} | {FIGURE} |"),
    ("| PAT (AED m) | (12.5) | -8.4 |", f"| PAT (AED m) | {FIGURE} | {FIGURE} |"),
    ("| Revenue INR Cr | 1,234.5 | 1,456.7 |", f"| Revenue INR Cr | {FIGURE} | {FIGURE} |"),
])
def test_a_currency_header_cell_keeps_its_cells_apart(text, expected):
    out = _screen(text)
    assert out == expected
    assert out.count("|") == text.count("|")


@pytest.mark.parametrize("text", [
    "| Particulars (Rs. in Crore) | FY24 | FY25 |",
    "| EBITDA margin (AED m) | 12.5% | 14.0% |",
    "| Prices (USD) | rose | fell |",
    "- Loans in (AED) and (USD) are common.",
    "- Read the (INR Cr) columns with the notes.",
])
def test_a_currency_header_with_no_amount_after_it_stays(text):
    assert _screen(text) == text


# ======================================= VS-7: regional codes, signs, sub-units
@pytest.mark.parametrize("value", [
    "RM 12.5 million", "RM12.5 million", "RM 1,250,000", "Rp 12.5 trillion", "Rp12.500",
    "12.5 million TL", "TL 125 million", "₺12.5 million", "Tk 125 crore", "Tk. 50 lakh",
    "৳125 crore", "₩12.5 billion", "฿12.5 million", "PHP 12.5 million", "₱12.5 million",
    "VND 125 billion", "₫125 billion", "LE 125 million", "RMB 12.5 million",
    "R.O. 5 million", "K.D. 1,250,000", "KSh 12.5 million", "₦12.5 billion",
    "125 billion tomans", "125 billion rials", "12.5 million ringgit", "125 billion rupiah",
    "125 crore taka", "12.5 million lira", "125 fils", "50 paise", "75 halalas", "500 baisa",
    "50 pence", "25 cents", "₪12.5 million", "12.5 million euro",
])
def test_regional_currencies_and_sub_units_are_figures(value):
    assert _screen(f"- Revenue of {value} in FY25") == f"- Revenue of {FIGURE} in FY25", value


@pytest.mark.parametrize("text, expected", [
    ("- A dividend of 15 fils per share", f"- A dividend of {FIGURE} per share"),
    ("- A dividend of 50 paise per share", f"- A dividend of {FIGURE} per share"),
    ("- DPS of 75 halalas", f"- DPS of {FIGURE}"),
    ("- Fees of 125 fils per unit", f"- Fees of {FIGURE} per unit"),
])
def test_a_sub_unit_per_share_is_a_figure(text, expected):
    assert _screen(text) == expected


# ======================================== VS-18: a dollar sign with its letters
@pytest.mark.parametrize("sign", ["S$", "HK$", "A$", "NT$", "C$", "NZ$", "R$", "US$", "AU$",
                                  "E£"])
def test_a_lettered_dollar_sign_goes_whole(sign):
    assert _screen(f"- Revenue of {sign}12.5 million") == f"- Revenue of {FIGURE}"
    assert _screen(f"- Revenue of {sign} 12.5 million") == f"- Revenue of {FIGURE}"


@pytest.mark.parametrize("text, expected", [
    ("- A loss of (₹12.3 crore)", f"- A loss of ({FIGURE})"),
    ("- A loss of (AED 5m) in FY25", f"- A loss of ({FIGURE}) in FY25"),
    ("- A loss of (USD 3 million).", f"- A loss of ({FIGURE})."),
    ("- A loss of AED (5.2m) in FY25", f"- A loss of {FIGURE} in FY25"),
])
def test_a_closing_bracket_goes_only_with_its_opening_one(text, expected):
    assert _screen(text) == expected


# ========================== VS-10: short codes next to a number in ordinary text
@pytest.mark.parametrize("text", [
    "- Commission the 2 RO plants before the summer.",
    "- Print 2 QR codes on every invoice.",
    "- Most launches are 2 BD and 3 BD apartments.",
    "- 2 SR grades and 3 KD units.",
    "- Phase 2 RO capacity is 500 KLD.",
    "- Install 4 RO membranes per skid.",
    "- RM costs are 60% of sales.",
    "- RM 2 and RM 3 grades differ.",
    "- RM 62.5% of sales is typical for a mill.",
    "- Add 2 TL and 3 LE roles.",
    "- Euro 6 norms apply to trucks; Euro 4 is phased out.",
    "- The firm won 3 tenders last year.",
    "- PHP 8 and PHP 8.2 upgrades are due.",
    "- Equity IRR 14.5% and project IRR 12 percent are the hurdles.",
    "- Re-rating is likely after Re 1 face value splits.",
    "- Growth of 12 per cent is typical.",
    "- Meters talk over RS 485 and RS-232 ports.",
])
def test_a_short_code_or_word_beside_a_small_number_is_ordinary_text(text):
    assert _screen(text) == text


@pytest.mark.parametrize("value", [
    "QR 1,250,000", "RO 2.5 million", "BD 7.5", "KD 12 million", "SR 50 million",
    "12.5 million QR", "1,250 KD", "RO 12,500", "QR 5-10 million", "SR 1.5bn", "BD (2.5m)",
    "PHP 1,250,000", "IRR 125 billion", "Re. 0.50", "RS. 500 CRORE", "RS 5,00,000",
])
def test_a_short_code_with_a_grouped_decimal_or_scaled_amount_is_a_figure(value):
    assert _screen(f"- a limit of {value} today") == f"- a limit of {FIGURE} today", value


# ==================================== percentages and multiples stay, everywhere
@pytest.mark.parametrize("text", [
    "- USD 5% and INR 7.5% coupons are typical.",
    "- (AED) 12.5% of sales.",
    "- Dirhams 5% weaker.",
])
def test_a_rate_beside_a_currency_stays(text):
    assert _screen(text) == text


# ===================== VS-11: the log redactor's shapes and ordinary guidance
@pytest.mark.parametrize("text", [
    "- Bearer instruments are not acceptable as security.",
    "- Bearer securities and bearer debentures should be avoided.",
    "- Avoid bearer securities/debentures/warrants as collateral.",
    "- Bearer Certificates and BEARER INSTRUMENTS stay.",
    "- The trend over 2022 2023 2024 should be read with the order book.",
    "- Years 2021 2022 2023 2024 show the cycle.",
    "| 2022 2023 2024 |",
    "- Compare FY23 FY24 FY25 margins in one table.",
    "- Compare FY22 FY23 FY24 FY25 margins.",
    "- CY22 CY23 CY24 volumes rose.",
    "- CY21 CY22 CY23 CY24 CY25 volumes rose.",
    "- PM10 PM25 SO2X limits apply.",
    "- Grades E250 E350 E410 and BS4 BS6 norms apply.",
])
def test_ordinary_guidance_with_an_identifier_shape_stays(text):
    assert _screen(text) == text


@pytest.mark.parametrize("value", [
    "Bearer abcdefgh12345678", "Bearer eyJhbGciOiJIUzI1NiJ9", "Bearer abc.def_ghi~jkl",
    "Bearer abcdefghijklmnopqrstuvwxyz", "Bearer AbCdEfGhIjKl",
    "1234 5678 9012", "2345 6789 0123", "4111 1111 1111 1111", "2022 2023 2024 5678",
    "AE07 0331 2345 6789 0123 456", "GB82WEST12345698765432", "GB82 WEST 1234 5698 7654 32",
    "SA03 8000 0000 6080 1016 7519", "DE89 3704 0044 0532 0130 00",
    "QA58 DOHB 0000 1234 5678 90AB CDEF G", "KW81 CBKU 0000 0000 0000 1234 5601 01",
    "BH67 BMAG 0000 1299 1234 56", "OM81 0180 0000 0129 9123 456", "BE68 5390 0754 7034",
])
def test_identifiers_are_still_removed(value):
    out, removals = screen.screen_text(f"- quote {value} here", "x", NOBODY)
    assert out == f"- quote {IDENTIFIER} here", (value, out)
    assert [r["kind"] for r in removals] == ["identifier"]


def test_an_iban_followed_by_a_word_in_capitals_ends_at_its_length():
    assert _screen("- pay BE68 5390 0754 7034 AND quote it") == f"- pay {IDENTIFIER} AND quote it"


def test_after_the_word_iban_any_length_is_taken():
    assert _screen("- IBAN: AE07 0331 2345 6789 0123 here") == f"- IBAN: {IDENTIFIER} here"
    assert _screen("- IBAN XX12 3456 7890 1234 here") == f"- IBAN {IDENTIFIER} here"


def test_after_authorization_a_bearer_word_is_a_credential():
    out = _screen("- send Authorization: Bearer abcdefghijkl with it")
    assert out == f"- send Authorization: {IDENTIFIER} with it"


def test_a_bearer_token_leaves_the_full_stop_of_its_sentence():
    assert _screen("- Use Bearer abc123def456.") == f"- Use {IDENTIFIER}."


def test_the_log_redactor_keeps_its_broader_rules_for_logs():
    assert logredact.redact("Bearer instruments are fine") == "Bearer [REDACTED] are fine"
    assert logredact.redact("over 2022 2023 2024") == "over [REDACTED_AADHAAR]"
    assert logredact.redact("Bearer abcdefgh12345678") == "Bearer [REDACTED]"


# ================================================ VS-17: the email pattern
_OLD_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_EMAIL = next(p for m, p in logredact.REDACTION_PATTERNS if m == "[REDACTED_EMAIL]")
_LOG_LINES = [
    "user test.person@example.com signed in",
    "GET /api/users?email=test.person@example.com HTTP/1.1 200",
    "GET /api/users/test.person@example.com/roles HTTP/1.1 200",
    "Reply-To: mailto:test.person@example.com",
    "From: Test Person <test.person@example.com>",
    "To: <test.person+kb@example.com>, <ops+alerts@example.com>",
    "smtp to test.person@mail.eu.contoso.example.co.uk accepted",
    "{\"email\":\"Test.Person@Example.COM\",\"role\":\"admin\"}",
    "upstream https://svc:s3cret@db.contoso.example:5432/cam",
    "ref=abc.def-ghi%2Btest.person@example.com",
    "address " + "a" * 65 + "@example.com in a line",
    "local part of 64 " + "b" * 64 + "@example.com",
    ("GET /login?next=https%3A%2F%2Fapp.contoso.example%2Fadmin%2Fknowledge%2Fuploads"
     "%3Fowner%3Dtest.person@contoso.example HTTP/1.1"),
    "x" * 70 + ".test.person@example.com",
    "test.person@" + "d" * 250 + ".example.com",
    "test.person@example." + "c" * 30,
    "tëst.person@example.com (accented)",
    "TEST.PERSON@EXAMPLE.COM",
    "a@b.co",
]


@pytest.mark.parametrize("line", _LOG_LINES)
def test_the_email_pattern_redacts_what_the_unanchored_one_did(line):
    assert _EMAIL.sub("<E>", line) == _OLD_EMAIL.sub("<E>", line)


def test_a_long_run_before_the_at_sign_is_redacted_whole():
    line = ("GET /login?next=https%3A%2F%2Fapp.contoso.example%2Fadmin%2Fknowledge%2Fuploads"
            "%3Fowner%3Dtest.person@contoso.example HTTP/1.1")
    assert logredact.redact(line) == "GET /login?next=[REDACTED_EMAIL] HTTP/1.1"
    assert _screen("- see " + "a" * 65 + "@example.com now") == f"- see {IDENTIFIER} now"


# ====================== FIX3 principle 1: identifiers after their cue word (V3-4,
# V3-11, V3-12, V3-18). The cue stays and the value goes, whatever its format:
# the formats of the bank's markets, and a cue generalises to formats nobody
# listed. Every value here is invented.
_CUED = [
    # India
    ("PAN", "AAACN1234Q"), ("PAN No.", "AABCT1234C"), ("Pan Card No.", "ABCPE1234F"),
    ("PAN:", "abcpe1234f"), ("pan", "abcpe1234f"), ("GSTIN", "29AABCN1234Q1Z5"),
    ("GST No.:", "27AAACN1234Q1Z9"), ("GSTIN:", "07aagct9012k2z3"),
    ("GST Registration No.", "33AAFCN4321M1ZQ"), ("CIN", "U27100MH2005PTC123456"),
    ("CIN:", "L65910DL1994PLC056789"), ("LLPIN", "AAB-1234"), ("LLPIN:", "AAX-9876"),
    ("DIN No.", "0123 4567"), ("TAN", "MUMA12345B"), ("TAN No.", "DELN09876C"),
    ("Udyam Registration No.", "UDYAM-MH-12-0012345"), ("UAM No.", "MH26E0012345"),
    ("Udyog Aadhaar", "MH26E0012345"), ("IEC No.", "0512345678"), ("IEC Code", "AABCN1234Q"),
    ("Aadhaar No.", "2345-6789-0123"), ("Aadhaar", "3456 7890 1234"), ("UID", "4567 8901 2345"),
    ("EPIC No.", "ABC1234567"), ("Voter ID", "XYZ7654321"), ("Passport No.", "K1234567"),
    ("passport", "Z7654321"), ("Passport Number:", "J8765432"), ("IFSC", "NWND0001234"),
    ("IFSC Code:", "CTSO0ABCDEF"), ("MICR", "400123456"), ("UPI ID", "contoso.pay@okaxis"),
    ("VPA", "test.person@ybl"), ("Folio No.", "NWND0012345"), ("Policy No.", "12345678/00"),
    ("Client ID", "12345678"), ("DP ID", "IN301234"), ("Survey No.", "1234/5"),
    ("Driving Licence", "MH12-20110012345"), ("Membership No.", "123456"),
    # the Gulf
    ("EID", "784199012345678"), ("TRN", "100-2345-6789-0003"), ("VAT No.", "300012345600003"),
    ("CR No.", "1010123456"), ("C.R. No.", "12345-1"), ("Commercial Registration No.", "4030 1234 56"),
    ("Trade Licence No.", "123456"), ("Trade License", "789012"), ("TL No.", "765432"),
    ("Licence No.", "CN-1234567"), ("Iqama No.", "2123-456-789"), ("Civil ID No.", "287010112345"),
    ("QID", "287-6341-2345"), ("CPR No.", "880-112-345"), ("National ID", "1012-3456-78"),
    # Malaysia and Singapore
    ("MyKad", "880101-10-1234"), ("IC No.", "900215-14-5678"), ("NRIC No.", "750505-08-5432"),
    ("Company No.", "1234567-X"), ("SSM No.", "201901012345"), ("ROC No.", "123456-A"),
    ("NRIC", "S1234567D"), ("FIN No.", "G7654321K"), ("UEN", "201912345K"), ("UEN:", "53123456A"),
    ("UEN", "T08LL1234A"),
    # Indonesia, Turkey, Pakistan, Bangladesh, Sri Lanka
    ("NIK", "3171 0123 4567 8901"), ("NPWP", "01.234.567.8-901.000"), ("NIB", "9120001234567"),
    ("TCKN", "123 456 789 01"), ("T.C. Kimlik No.", "12345678901"), ("VKN", "123 456 7890"),
    ("Vergi No.", "1234567890"), ("MERSIS No.", "0123-4567-8901-2345"),
    ("Ticaret Sicil No.", "123456"), ("CNIC", "12345-1234567-1"), ("NTN", "1234567-8"),
    ("STRN", "32-77-8761-234-56"), ("e-TIN", "1234-5678-9012"), ("TIN", "123-456-789"),
    ("BIN", "000123456-0101"), ("NIC No.", "851234567V"), ("NIC No.", "198512345678"),
    # the UK and the US
    ("Company No.", "SC123456"), ("Company Number", "01234567"), ("NINO", "QQ 12 34 56 C"),
    ("NI No.", "QQ123456C"), ("VAT No.", "GB 123 4567 89"), ("UTR", "12345 67890"),
    ("SSN", "123-45-6789"), ("EIN", "12-3456789"), ("ITIN", "912-70-1234"),
    ("FEIN", "98-7654321"),
    # securities and banks
    ("LEI", "5493001KJTIIGC8Y1R12"), ("LEI Code", "984500ZZ12NWND0XYZ83"),
    ("ISIN", "INE123A01016"), ("CUSIP", "38259P508"), ("SEDOL", "B0YBKJ7"),
    ("SWIFT", "NWNDAEADXXX"), ("SWIFT Code:", "CTSOINBB"), ("BIC", "FBKMSGSG"),
    ("SWIFT/BIC", "TSPNGB2L"), ("Sort Code", "12-34-56"),
    # elsewhere in the markets
    ("BR No.", "12345678-000"), ("KRA PIN", "A012345678Z"), ("Ghana Card", "GHA-123456789-0"),
    ("USCC", "91310000MA1FL1234X"), ("HRB", "123456"), ("Citizenship No.", "12-01-75-12345"),
]


@pytest.mark.parametrize("cue, value", _CUED)
def test_an_identifier_after_its_cue_word_is_removed_and_the_cue_stays(cue, value):
    text = f"- The {cue} {value} was checked."
    out, removals = screen.screen_text(text, "x", NOBODY)
    assert out == f"- The {cue} {IDENTIFIER} was checked.", (cue, value, out)
    assert [r["kind"] for r in removals] == ["identifier"]


@pytest.mark.parametrize("text, expected", [
    # the held-out forms, and the same with the cue in other places
    ("- Current Account No.: 1234-5678-9012 is with the lead bank.",
     f"- Current Account No.: {IDENTIFIER} is with the lead bank."),
    ("- Account 0123-456789-001 is the escrow.", f"- Account {IDENTIFIER} is the escrow."),
    ("- Loan A/c no. 0045 1000 1234 56 is overdue.", f"- Loan A/c no. {IDENTIFIER} is overdue."),
    ("- The escrow a/c 5010-0123-4567-89 is open.", f"- The escrow a/c {IDENTIFIER} is open."),
    ("- The savings account 1234 5678 90 is linked.",
     f"- The savings account {IDENTIFIER} is linked."),
    ("- The CC A/c 1234-567-890 is overdrawn.", f"- The CC A/c {IDENTIFIER} is overdrawn."),
    ("- Credit Card No. 4111-1111-1111-1111 was used.",
     f"- Credit Card No. {IDENTIFIER} was used."),
    ("- Aadhaar No. 2345-6789-0123 was verified.", f"- Aadhaar No. {IDENTIFIER} was verified."),
    ("- The guarantor's pan abcpe1234f was verified.",
     f"- The guarantor's pan {IDENTIFIER} was verified."),
    ("- The PAN is AAACN1234Q and the GSTIN is 29AAACN1234Q1Z5.",
     f"- The PAN is {IDENTIFIER} and the GSTIN is {IDENTIFIER}."),
    ("- Passport No. K1234567, issued at Mumbai.", f"- Passport No. {IDENTIFIER}, issued at Mumbai."),
    ("- Loan A/c No. 0045-1000-1234 and A/c No. 0045-1000-5678 are both overdue.",
     f"- Loan A/c No. {IDENTIFIER} and A/c No. {IDENTIFIER} are both overdue."),
])
def test_hyphenated_and_spaced_numbers_after_a_cue_go_whole(text, expected):
    assert _screen(text) == expected


# ====== FIX3 principle 1: the shapes that are identifiers wherever they stand
@pytest.mark.parametrize("value", [
    "29AABCN1234Q1Z5", "27AAACN1234Q1Z9",            # GSTIN
    "U27100MH2005PTC123456", "L65910DL1994PLC056789",  # CIN
    "UDYAM-MH-12-0012345", "Udyam-KR-03-0098765",      # Udyam
    "2345-6789-0123", "2345 6789 0123", "2345-6789 0123",  # Aadhaar, any of "- "
    "880101-10-1234", "900215-14-5678",                # MyKad
    "1234567-X", "123456-A",                           # a Malaysian company number
    "S1234567D", "G7654321K", "T1234567J",             # NRIC and FIN
    "201912345K", "53123456A", "T08LL1234A",           # UEN
    "851234567V", "912345678X",                        # a Sri Lankan NIC
    "12345-1234567-1",                                 # CNIC
    "01.234.567.8-901.000",                            # NPWP
    "1-2345-67890-12-3",                               # a Thai ID
    "900101-1234567", "123-45-67890",                  # a Korean ID and business number
    "123-45-6789",                                     # SSN
    "QQ 12 34 56 C", "AB123456C",                      # NINO
    "A123456(7)",                                      # HKID
    "A012345678Z",                                     # a Kenyan PIN
    "GHA-123456789-0",                                 # a Ghana card
    "5493001KJTIIGC8Y1R12", "213800EXAMPLE0TST177",    # LEI, with its check digits
    "INE999Z01012", "SG9999ZZ0010",                    # ISIN, with its check digit
    "contoso.pay@okaxis", "testperson@ybl",            # UPI handles
])
def test_a_distinctive_identifier_shape_goes_without_a_cue(value):
    out, removals = screen.screen_text(f"- The record shows {value} for the firm.", "x", NOBODY)
    assert out == f"- The record shows {IDENTIFIER} for the firm.", (value, out)
    assert [r["kind"] for r in removals] == ["identifier"]


# =============================== FIX3 principle 1 and V3-10: phone numbers
@pytest.mark.parametrize("value", [
    # international, a bracketed area code too
    "+1 (212) 555-0147", "+91 (22) 2345 6789", "+44 (0)20 7946 0958", "+971-4-123 4567",
    "+91 98111 22334", "+60 3-2345 6789", "+90 212 345 67 89", "0091 22 2345 6789",
    # national, with the trunk 0: bracketed, hyphenated or spaced
    "(022) 2345-6789", "(022) 2345 6789", "(04) 123 4567", "(02) 8123 4567", "(021) 2345678",
    "022-2345 6789", "022 2345 6789", "011-23456789", "011 234 5678", "03-2345 6789",
    "012-345 6789", "0300-1234567", "01712-345678", "0212 345 67 89", "021-2345678",
    "0812-3456-7890", "090 123 45 67", "020 7946 0958", "01632 960123", "010-1234-5678",
    "011 2 345678", "0532 123 45 67", "0803 123 4567", "024 3823 4567",
    "050-7654321", "055 123 4567",
    # an Indian mobile with a space after five digits
    "98765 43210", "094471 23456", "+91-98765 43210",
    # North America
    "(212) 555-0147", "212-555-0147", "1-212-555-0147",
])
def test_a_phone_number_goes_without_a_cue(value):
    out, removals = screen.screen_text(f"- Reach the team via {value} today.", "x", NOBODY)
    assert out == f"- Reach the team via {IDENTIFIER} today.", (value, out)
    assert [r["kind"] for r in removals] == ["identifier"]


@pytest.mark.parametrize("text, expected", [
    ("- Tel 6123 4567 for the desk.", f"- Tel {IDENTIFIER} for the desk."),
    ("- Tel: 2345 6789.", f"- Tel: {IDENTIFIER}."),
    ("- Mobile 138 1234 5678 is the CFO's.", f"- Mobile {IDENTIFIER} is the CFO's."),
    ("- The CFO's phone is 212.555.0147.", f"- The CFO's phone is {IDENTIFIER}."),
    ("- WhatsApp 9123 4567 only.", f"- WhatsApp {IDENTIFIER} only."),
    ("- Ph. 4123 4567 after six.", f"- Ph. {IDENTIFIER} after six."),
    ("- Mob. 9123-4567 any time.", f"- Mob. {IDENTIFIER} any time."),
    ("- Fax +852 2345 6789.", f"- Fax {IDENTIFIER}."),
    ("- Contact No. 2345-6789 for the agent.", f"- Contact No. {IDENTIFIER} for the agent."),
    ("- The Singapore desk is 6123 4567.", f"- The Singapore desk is {IDENTIFIER}."),
    ("- The Hong Kong office: 2345 6789.", f"- The Hong Kong office: {IDENTIFIER}."),
    ("- The branch line is 01 123 456.", f"- The branch line is {IDENTIFIER}."),
])
def test_a_phone_shaped_run_after_a_phone_cue_goes(text, expected):
    assert _screen(text) == expected


# ============================================ V4-1: two phone numbers in a row
# The national-number rule reads up to five groups and keeps a head of 9 to 12
# digits; the cue-led one keeps up to 15. The scan reads again from the end of
# the head a rule keeps, and a head never takes the next number's area code.
_PHONE_RUNS = [
    ("- Phones: 022 2345 6789 022 2345 6790.", f"- Phones: {IDENTIFIER} {IDENTIFIER}."),
    ("| Branch phones | 022 2345 6789 022 2345 6790 |",
     f"| Branch phones | {IDENTIFIER} {IDENTIFIER} |"),
    ("- Landlines 011 2345 6789 011 2345 6780 are listed.",
     f"- Landlines {IDENTIFIER} {IDENTIFIER} are listed."),
    ("- The desks are on 04 123 4567 04 765 4321 in Dubai.",
     f"- The desks are on {IDENTIFIER} {IDENTIFIER} in Dubai."),
    ("- Contact 0300 1234567 0300 7654321 for the dealers.",
     f"- Contact {IDENTIFIER} {IDENTIFIER} for the dealers."),
    ("- Phones 0300-1234567 0300-7654321 are listed.", f"- Phones {IDENTIFIER} {IDENTIFIER} are listed."),
    ("- Mobile 98765 43210 98765 43211 are the promoters' numbers.",
     f"- Mobile {IDENTIFIER} {IDENTIFIER} are the promoters' numbers."),
    ("- Tel: 022 2345 6789 022 2345 6790", f"- Tel: {IDENTIFIER} {IDENTIFIER}"),
    ("- Tel.: 04 123 4567 04 765 4321", f"- Tel.: {IDENTIFIER} {IDENTIFIER}"),
    ("- Contact: 04 123 4567 04 765 4321", f"- Contact: {IDENTIFIER} {IDENTIFIER}"),
    ("- Tel 04 1234567 04 7654321", f"- Tel {IDENTIFIER} {IDENTIFIER}"),
    ("- Mob: 050 1234567 055 7654321", f"- Mob: {IDENTIFIER} {IDENTIFIER}"),
    ("- Mob: 98765-43210 98765-43211", f"- Mob: {IDENTIFIER} {IDENTIFIER}"),
    ("- Ph: 0484 2345678 0484 2345679", f"- Ph: {IDENTIFIER} {IDENTIFIER}"),
    ("- Ph: 042 3576 1234 042 3576 1235", f"- Ph: {IDENTIFIER} {IDENTIFIER}"),
    ("- Tel: 021-34567890 021-34567891", f"- Tel: {IDENTIFIER} {IDENTIFIER}"),
    ("- Tel 6123 4567 6123 4568 are the desks.", f"- Tel {IDENTIFIER} are the desks."),  # a card's shape
    ("- Mob: 98765-43210 98765-43211 98765-43212 any time.",
     f"- Mob: {IDENTIFIER} {IDENTIFIER} {IDENTIFIER} any time."),
    ("- Call 212.555.0147 212.555.0148 for the desk.",
     f"- Call {IDENTIFIER} {IDENTIFIER} for the desk."),
    ("- 04-1234567 04-7654321 are the desks.", f"- {IDENTIFIER} {IDENTIFIER} are the desks."),
    ("- 02 123 4567 02 765 4321 are the desks.", f"- {IDENTIFIER} {IDENTIFIER} are the desks."),
    ("- 011 123 4567 011 765 4321 are the desks.", f"- {IDENTIFIER} {IDENTIFIER} are the desks."),
    ("- IBANs BE68 5390 0754 7034 FR14 2004 1010 0505 0001 3M02 606 are on file.",
     f"- IBANs {IDENTIFIER} {IDENTIFIER} are on file."),
]


@pytest.mark.parametrize("text, expected", _PHONE_RUNS)
def test_two_phone_numbers_in_a_row_both_go(text, expected):
    assert _screen(text) == expected


# the refuter's shapes (V4-1), a few of them with a number the screen leaves
# ("2345 6790" after a slash): screening each again changes nothing
_RUNS_AGAIN = [text for text, _expected in _PHONE_RUNS] + [
    "Phones: 022 2345 6789, 022 2345 6790.", "Phones: 022 2345 6789 / 022 2345 6790.",
    "Phones: 022-23456789 022-23456790.", "Tel: 022-2345 6789 / 2345 6790",
    "Mobile: 98765 43210 98765 43211", "Mobile: 98765 43210, 98765 43211",
    "Mobile 98765 43210 / 98765 43211", "Ph: (0484) 2345678 2345679",
    "Phone: 011-23456789, 23456790", "Phone: 011-23456789 23456790",
    "098765 43210 098765 43211", "+91 98765 43210 +91 98765 43211",
    "Ph. 0484 2345678 9876543210", "050 123 4567 050 765 4321",
    "Tel: 04 1234567 Fax: 04 7654321", "Tel: 04 123 4567, Fax: 04 765 4321",
    "055 123 4567 056 765 4321", "Tel: 4412 3456 4498 7654", "Tel: 2245 6789 2245 6790",
    "Tel: +971 4 123 4567 Fax: +971 4 765 4321", "Tel: +971 4 123 4567 +971 4 765 4321",
    "Tel: +966 11 123 4567 / +966 11 765 4321", "Tel. No.: 022-23456789, 022-23456790",
    "Ph: 0484-2345678, 2345679", "Phones 022 2345 6789 and 022 2345 6790",
    "Tel: 022 2345 6789 Fax: 022 2345 6790", "Tel: 0484 2345678 Mob: 98765 43210",
    "| 022 2345 6789 | 022 2345 6790 |", "Tel:\n022 2345 6789\n022 2345 6790",
    "Mob: 9876543210 9876543211", "Mobile: +91 98765 43210 +91 98765 43211",
    "Contact: 011 2345 6789 / 9876543210", "Contact: 011 2345 6789 9876543210",
    "Call (212) 555-0147 (212) 555-0148 for the desk.",
    "Call +971 4 123 4567 +971 4 765 4321 for the desk.",
    "IBANs AE07 0331 2345 6789 0123 456 AE07 0331 2345 6789 0123 457 are on file.",
    "IBANs AE070331234567890123456 AE070331234567890123457 are on file.",
    "Mumbai bin 0300-1234567 0300-1234567\nTel\nNorthwind",
    "98765 \r\n 0300-1234567 0300-1234567\n Port Eng. Ltd123 CR",
    "(\"NPL\")- 0300-1234567 0300-1234567\n123456-1\nContoso",
    "050 123 " * 40, "04 123 4567 " * 20, "0300-1234567 " * 20, "98765 43210 " * 20,
    "Tel " + "022 2345 6789 " * 10, "Mobile " + "98765 43210 " * 10,
]


@pytest.mark.parametrize("text", _RUNS_AGAIN)
def test_screening_two_phone_numbers_in_a_row_again_finds_nothing(text):
    once, first = screen.screen_text(text, "x", NOBODY)
    twice, second = screen.screen_text(once, "x", NOBODY)
    assert twice == once and second == [], (text, once, twice)
    for r in first:
        assert once[r["start"]:r["end"]] == PLACEHOLDERS[r["kind"]]
    content = {"overview": "", "sections": {"s": text}}
    screened, _removals = screen.screen_content(content, NOBODY)
    again, removals = screen.screen_content(screened, NOBODY)
    assert again == screened and removals == [], (text, screened, again)


# ======================================= V3-17: the scale words of the markets
@pytest.mark.parametrize("value", [
    "TL 47 milyon", "TRY 2,5 milyar", "TL 3 trilyon", "TL 750 bin", "RM 3.2 juta", "RM 2 bilion",
    "Rp 450 miliar", "Rp 1,2 triliun", "Rp 750 ribu", "Rp 50 rb", "Rp 5 jt", "IDR 3 milyar",
    "VND 1.200 tỷ", "VND 500 triệu", "VND 5 nghìn tỷ", "PHP 3 bilyon", "PHP 50 libo",
    "Rs 5 arab", "Rs 50 hazar", "Tk 12 koti", "PKR 5 arab", "Rs 2 karod",
    "EUR 3,4 Mrd.", "EUR 500 Tsd.", "EUR 2 Milliarden", "EUR 3 milliards", "EUR 4 millones",
    "AED 5 مليون", "SAR 2 مليار", "₹ 5 करोड़", "INR 25 लाख", "Tk 3 কোটি", "RUB 5 млрд",
    "RMB 500万", "JPY 30億", "KRW 5억", "THB 50 ล้าน", "KES 5 milioni",
])
def test_a_scale_word_of_the_markets_goes_with_its_amount(value):
    assert _screen(f"- Revenue of {value} in FY25") == f"- Revenue of {FIGURE} in FY25", value


@pytest.mark.parametrize("text, expected", [
    ("| Revenue (Rp juta) | 1.234 | 2.345 |", f"| Revenue (Rp juta) | {FIGURE} | {FIGURE} |"),
    ("| Debt (TL milyon) | 47 | 52 |", f"| Debt (TL milyon) | {FIGURE} | {FIGURE} |"),
    ("| Sales (VND tỷ) | 1.200 | 1.350 |", f"| Sales (VND tỷ) | {FIGURE} | {FIGURE} |"),
    ("| Debt (RM juta) | 3.2 | 4.1 |", f"| Debt (RM juta) | {FIGURE} | {FIGURE} |"),
    ("- Net sales (Rp miliar): 1.234", f"- Net sales {FIGURE}"),
])
def test_a_scale_word_of_the_markets_in_a_currency_header(text, expected):
    assert _screen(text) == expected


@pytest.mark.parametrize("text", [
    "- A 50 MLD RO plant needs a membrane reserve.",
    "- Commission the 2 RO plants and a 20 MLD STP.",
    "- Volumes of 47 milyon tonnes and 3 juta units need no currency check.",
])
def test_a_scale_word_without_a_currency_stays(text):
    assert _screen(text) == text


# ==================== FIX3 principle 1: ordinary codes stay, with or without cues
_KEEP = [
    # standards
    "- ISO 9001:2015 certification is a minimum for export units.",
    "- ISO 14001:2015 and ISO 45001:2018 are expected of large plants.",
    "- IS 2062:2011 E250 BR plates are the usual input.",
    "- IS 1786:2008 Fe 500D bars carry a BIS licence under IS 1786.",
    "- EN 10025-2 S355JR and ASTM A36 are common structural grades.",
    "- API 5L X52 PSL2 line pipe needs mill test certificates to EN 10204 3.1.",
    "- ASTM A106 Gr. B and ASME Section VIII Div. 1 apply to pressure parts.",
    "- DIN 17100 St 37-2 and DIN EN 10204 certificates are still quoted.",
    "- JIS G3101 SS400 and GB/T 700 Q235B are the Asian equivalents.",
    "- IEC 61215 and IEC 61730 certify solar modules; IEC 62109 covers inverters.",
    "- IEC 60034-30-1 IE3 motors are now the floor.",
    "- IEEE 1547 governs grid interconnection.",
    "- IATF 16949:2016 is required by most automotive OEMs.",
    "- ISO 22000:2018 and FSSC 22000 v6 apply to food processors.",
    "- 21 CFR Part 11 and WHO-GMP audits matter for exporters.",
    "- UCP 600, ISBP 821 and URDG 758 govern trade instruments.",
    "- ISP98 governs standby letters of credit.",
    "- INCOTERMS 2020 CIF and FOB terms shift the freight risk.",
    "- ISO 31000:2018 is the risk framework most boards cite.",
    "- IP67-rated enclosures and NEMA 4X boxes cost more.",
    "- PN 16 flanges and DN 150 valves are standard sizes.",
    "- ISO 3166-1 alpha-2 codes name the countries.",
    # HS, HSN, SAC and industry codes
    "- HS 7208.10 and HS 7208 10 00 cover hot-rolled coils.",
    "- HSN 7208 and HSN code 7208 10 00 attract the same rate.",
    "- HSN 72081000 is the eight-digit line in the GST invoice.",
    "- HS code 0402 10 10 covers milk powder.",
    "- HSN 0901 11 10 00 is green coffee in the ten-digit tariff.",
    "- Tariff heading 3004 90 99 covers most formulations.",
    "- SAC 9983 applies to professional services.",
    "- NIC 2008 code 24101 and NAICS 331110 describe integrated steel.",
    "- SIC 3312 and NACE C24.10 are the older codes.",
    # sections, rules, forms and returns
    "- Section 43B(h) disallows MSME dues unpaid beyond 45 days.",
    "- Rule 86B limits ITC use for large taxpayers.",
    "- Form 26AS and AIS should reconcile with the books.",
    "- Form 3CD and Form 3CEB are the tax audit reports.",
    "- GSTR-1, GSTR-3B and GSTR-9C should agree.",
    "- Form INC-20A, Form MGT-7A and Form AOC-4 XBRL are annual filings.",
    "- Form DIR-3 KYC is due every year for each director.",
    "- Section 185 and Section 186 limit loans to directors.",
    "- Section 80-IA and Section 10AA benefits have sunset dates.",
    "- Rule 11UA sets the valuation for share issues.",
    "- Schedule III of the Companies Act, 2013 sets the format.",
    "- Notification No. 12/2017-Central Tax (Rate) lists the exemptions.",
    "- Circular No. 15/2023 changed the timelines.",
    "- RBI/2023-24/123 DOR.STR.REC.12/21.04.048/2023-24 governs restructuring.",
    "- The Prospectus Regulation (EU) 2017/1129 applies to listings.",
    "- The EU CPR 305/2011 applies to cables in buildings.",
    "- SA 570 (Revised) and Ind AS 116 change the lease numbers.",
    "- IFRS 9 Stage 2 and Basel III buffers drive the pricing.",
    # years, ranges, periods and dates
    "- FY2024-25 and FY 2023-24 margins should be compared.",
    "- Accounts for 2022-23 and 2023-24 were audited.",
    "- The accounts 2022 2023 2024 show the cycle.",
    "- Audited Accounts FY24 are due by 30 September 2024.",
    "- Q3FY25 and H1 CY2024 results are seasonal.",
    "- The 2019-2024 period saw two downturns.",
    "- The policy changed on 31.03.2025 and again on 01.04.2025.",
    "- Dates such as 31/03/2025, 31-03-2025 and 2025-03-31 appear in sanctions.",
    "- The licence was renewed for 2024-25.",
    "- The account statements for 2023 and 2024 should be read together.",
    "- Contact the RM on 01.04.2025 for the renewal.",
    "- Call the auditor in 2025-26 for the review.",
    # grades, models and products
    "- Fe 500D, Fe 550D and M25 concrete are the usual specifications.",
    "- 53 Grade cement and PPC sell at different prices.",
    "- SS 304, SS 316L and AISI 304 are the stainless grades.",
    "- 407-class light trucks and 2518-class haulage trucks dominate the fleet.",
    "- 3DX-class backhoe loaders and 20-tonne excavators are the usual collateral.",
    "- 737-800 jets and 72-600 turboprops are leased.",
    "- New narrow-body deliveries slipped to 2026.",
    "- BS-VI norms apply from 1 April 2020; Euro 6 applies in the Gulf.",
    "- i7-12700 desktops and E5-2690 servers are depreciated over 5 years.",
    "- PCIe 4.0 and USB 3.0 are standard on new boards.",
    "- A 2 x 660 MW plant and 4 x 25 MW units differ in heat rate.",
    "- A 1.2 MTPA mill and a 3,000 TCD sugar plant are mid-sized.",
    "- A 50 MLD STP and a 20 MLD RO plant serve the industrial park.",
    # percentages, ratios and multiples
    "- LTV of 75% and DSCR of 1.25x are the floor.",
    "- A 70:30 debt-equity ratio and a 1:1.5 margin are typical.",
    "- The 1:2:4 concrete mix is the older specification.",
    "- MCLR + 1.25% and T-bill + 2.10% are the benchmarks.",
    "- SMA-0, SMA-1 and SMA-2 trigger at 30, 60 and 90 days.",
    "- A1+ and AA (Stable) are the ratings.",
    "- Tenors of 3-5-7 years and the 10-20-30 rule are common.",
    # places and postal codes
    "- PIN 400001 and PIN code 110001 are the head-office districts.",
    "- The Pincode 560001 area holds most IT parks.",
    "- P.O. Box 12345, Dubai is the usual address form.",
    "- Postcode EC2V 7HH is in the City of London.",
    # cue words with no identifier after them
    "- Check the PAN and GSTIN of every guarantor.",
    "- PAN India presence and pan-India dealers help.",
    "- The CIN format has 21 characters.",
    "- Verify the IFSC code format and the SWIFT gpi status.",
    "- SWIFT MT700 and MT760 messages carry trade instruments.",
    "- SWIFT MESSAGES AND LC ISSUANCE",
    "- LEI is mandatory for large borrowers under the RBI rules.",
    "- The Account Aggregator framework shares bank statements.",
    "- Accounts for 25% of sales come from one buyer.",
    "- Passport Seva Kendra visits are not needed.",
    "- Mobile banking 2.0 and UPI Lite are growing.",
    "- Tel Aviv 35 index levels are quoted.",
    "- Contact the RM for 2 days of data.",
    "- Call options in 2026 and 2027 are exercisable.",
    "- The office is in Tower 2, Level 14.",
    "- Udyam Registration is free and online.",
    "- The TIN 2.0 reforms changed the return.",
    "- Trade Licence renewal in 2025 needs the lease.",
    "- Policy rate cuts of 50 bps are expected.",
    "- Folio management is outsourced to the RTA.",
    "- Plot 12, Sector 18 is the usual address form.",
    "- CR 2024 amendments changed the filings.",
    "- The DIN 912 bolts and DIN 933 screws are imported.",
    "- The NIC code 24101 is integrated steel.",
    "- A DSCR of 1.25x; Fees are paid upfront.",
    "- Toll-free 1800 numbers and the 24x7 helpline are listed.",
    "- 1000 2000 3000 4000 TPD capacities are typical.",
    "- The 2022 2023 2024 trend should be read with the order book.",
    "| Particulars | FY23 | FY24 | FY25 |",
    "| Grade | Fe 500D | Fe 550D |",
    "- HRC prices ranged 55000-60000 per tonne in the year.",
    "- Volumes of 65000 70000 tonnes a quarter are normal.",
]


def test_the_keep_list_is_long_enough():
    assert len(_KEEP) >= 80


@pytest.mark.parametrize("text", _KEEP)
def test_an_ordinary_code_stays(text):
    assert _screen(text) == text


def test_the_keep_list_stays_as_one_guide():
    content = {"overview": "", "sections": {f"s{k}": t for k, t in enumerate(_KEEP)}}
    out, removals = screen.screen_content(content, NOBODY)
    assert out["sections"] == content["sections"]
    assert removals == []


def test_screening_screened_identifiers_and_phones_finds_nothing():
    text = "\n".join(f"- The {cue} {value} was checked." for cue, value in _CUED)
    text += "\n- Reach (022) 2345-6789, 98765 43210, +1 (212) 555-0147 and Tel 6123 4567."
    text += "\n- The record shows 29AABCN1234Q1Z5, S1234567D and 880101-10-1234."
    once, first = screen.screen_text(text, "x", NOBODY)
    twice, second = screen.screen_text(once, "x", NOBODY)
    assert first and twice == once and second == []
    for r in first:
        assert once[r["start"]:r["end"]] == PLACEHOLDERS[r["kind"]]


# ======================================= screening screened text finds nothing
def test_screening_screened_figures_finds_nothing():
    text = ("- Net sales (Rs. in lakhs): 12,345 and RM 12.5 million.\n"
            "| PAT (INR Cr) | (12.5) | 8.4 |\n"
            "- A limit of Rupees Five Crore Only; S$12.5 million; (₹12.3 crore).\n"
            "- IBAN: AE07 0331 2345 6789 0123 and Bearer abcdefgh12345678.")
    once, first = screen.screen_text(text, "x", NOBODY)
    twice, second = screen.screen_text(once, "x", NOBODY)
    assert first and twice == once and second == []
    for r in first:
        assert once[r["start"]:r["end"]] == PLACEHOLDERS[r["kind"]]


# ============================================== linear: adversarial shapes
_SHAPES = {
    # headers and table cells
    "bracketed header": "(AED m) ",
    "header with in": "(Rs. in lakhs) | ",
    "open brackets": "(",
    "cells": "| 1,234 ",
    "header then cells": "(INR Cr) | 1 | (2) ",
    "bars": "|",
    # short codes and regional signs
    "short code and digit": "RM 1 ",
    "digit and short code": "2 RO ",
    "short code and group": "RO 1,",
    "lettered dollar": "HK$",
    "capitals before dollar": "AAA$",
    "dollars": "$",
    "signs": "₹₺৳₩",
    # words
    "number words": "five ",
    "hundred and": "one hundred and ",
    "quarter of a": "a quarter of a ",
    "point five": "point five ",
    "million words": "two million ",
    "currency word": "Rupees five ",
    "nation word": "US dollars ",
    "nation only": "Saudi ",
    "euro and won": "Euro 6 won 3 ",
    # chains and brackets
    "crore chain": "Rs 2 crore 50 ",
    "crore": "2 crore ",
    "bracketed number": "(12.3) ",
    "minus sign": "-₹",
    "rate": "AED 5 % ",
    # email
    "letters": "a",
    "dotted letters": "a.",
    "at signs": "a@",
    "at dot": "@a.",
    "64 letters and at": "b" * 64 + "@",
    # identifiers
    "iban start": "AE07 ",
    "iban groups": "AE07 0331 ",
    "iban unspaced": "AE070331",
    "period runs": "CY22 CY23 CY24 ",
    "bearer": "Bearer ",
    "bearer words": "bearer securities/",
    "years": "2022 ",
    # FIX3: identifiers after a cue
    "cue words": "PAN ",
    "cue and number word": "Passport No. ",
    "cue and filler words": "GST Registration No. is ",
    "account words": "Account ",
    "account and groups": "A/c 1234 ",
    "cue and hyphen groups": "TIN 12-",
    "cue and slash groups": "Licence No. 12/",
    "pan cue any case": "pan ",
    "pan cue and letters": "pan abcpe",
    "swift cue": "SWIFT ",
    "swift cue and letters": "SWIFT NWNDAEAD ",
    "ifsc cue": "IFSC Code ",
    "upi cue": "UPI ID a.",
    "sedol cue": "SEDOL B0Y",
    # FIX3: identifier shapes without a cue
    "gstin start": "29AABCN",
    "cin start": "U27100MH",
    "udyam start": "UDYAM-MH-",
    "hyphen digits": "1-",
    "hyphen pairs": "12-",
    "ssn start": "123-45-",
    "mykad start": "880101-",
    "cnic start": "12345-1234567-",
    "nric start": "S1234567",
    "uen start": "201912345",
    "npwp start": "01.234.",
    "thai start": "1-2345-",
    "nino start": "AB 12 ",
    "hkid start": "A123456(",
    "lei run": "5493001KJTIIGC8Y1R12",
    "isin run": "INE123A01016 ",
    "upi handles": "a@okaxis ",
    "digit run": "1234567890",
    "letters and digits": "a1",
    # FIX3: phones
    "phone cue": "Tel ",
    "phone cue and pairs": "Tel 12 ",
    "phone cue and is": "office is ",
    "bracketed area code": "(022) ",
    "open bracket and zero": "(0",
    "trunk zero": "0 ",
    "zeros": "0",
    "trunk groups": "012-",
    "mobile groups": "98765 ",
    "north american groups": "212-",
    "international bracket": "+1 (",
    "plus signs": "+",
    "tariff words": "HSN 0402 ",
    # FIX3: scale words
    "scale word": "milyon ",
    "short code and scale word": "TL 47 milyon ",
    "decimal comma and scale word": "Rp 1,2 juta ",
    "glued scale": "RMB 500万",
    "native scale": "AED 5 مليون ",
}
_PREFIXES = {"x@ then a dotted domain": ("x@", "a."), "a@ then b.": ("a@", "b."),
             "bearer then a long token": ("Bearer ", "a"), "header then many cells": ("(INR Cr) ", "| 1,234 "),
             "cue then spaces": ("PAN", " "), "cue then one long token": ("Passport No. ", "K1"),
             "account cue then digits": ("Account No. ", "1"), "phone cue then digits": ("Tel ", "1"),
             "phone cue then spaces": ("Tel", " "), "trunk zero then digits": ("0", "1"),
             "upi cue then a long handle": ("UPI ", "a"), "swift cue then capitals": ("SWIFT ", "A")}


def _shape(unit: str, size: int, prefix: str = "") -> str:
    return prefix + unit * ((size - len(prefix)) // len(unit))


def _scan(matcher, text: str) -> float:
    """One scan's time, with the garbage collector paused: late in a run of the
    whole suite its heap is large, and a full collection that falls inside a
    scan of a few milliseconds is no time of the pattern's."""
    enabled = gc.isenabled()
    gc.disable()
    try:
        started = time.perf_counter()
        for _found in matcher.finditer(text):
            pass
        return time.perf_counter() - started
    finally:
        if enabled:
            gc.enable()


def _within(small: float, large: float) -> bool:
    """The bounds the test holds a pattern to (below)."""
    return large < 0.5 and large < max(10 * small, 0.05)


def _times(matcher, small_text: str, large_text: str) -> tuple[float, float]:
    """The scan times of both texts. A pair over the bounds is timed twice more
    and the best of each kept, so one stall of the machine is not read as a
    pattern that is not linear; one that is not stays over them every time."""
    small, large = _scan(matcher, small_text), _scan(matcher, large_text)
    for _again in range(2):
        if _within(small, large):
            break
        small = min(small, _scan(matcher, small_text))
        large = min(large, _scan(matcher, large_text))
    return small, large


@pytest.mark.parametrize("label", [*_SHAPES, *_PREFIXES])
def test_every_figure_and_identifier_pattern_is_linear(label):
    prefix, unit = _PREFIXES.get(label, ("", _SHAPES.get(label)))
    small_text, large_text = _shape(unit, 100_000, prefix), _shape(unit, 400_000, prefix)
    for k, (_priority, _kind, matcher) in enumerate(screen._PATTERNS):
        small, large = _times(matcher, small_text, large_text)
        assert large < 0.5, (label, k, small, large)
        # four times the text takes about four times as long, never sixteen
        assert large < max(10 * small, 0.05), (label, k, small, large)
