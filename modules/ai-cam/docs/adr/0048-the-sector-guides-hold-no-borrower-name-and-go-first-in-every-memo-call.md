# ADR-0048 — The sector guides hold no borrower name and go first in every memo call

**Status:** accepted · **Date:** 2026-11-09
**Amended by:** ADR-0051 (D-23): the notes, merge and edit-notes calls set no output cap (`CAM_KNOWLEDGE_MAX_OUTPUT_TOKENS` is gone); a reply runs to the model's own maximum.
**Amended by:** ADR-0052 (D-24): a sector's guide is now called an Industry guide, and a Sub-industry (an industry of the master) may have a guide of its own, `sub-<code>`, sent after its Industry's.
**Decisions:** D-11 to D-18 (`.rearchitecture/DECISIONS.md`). D-6 to D-9 hold here as everywhere:
tests run offline, a bad value is refused when it is written, new audit actions join an existing
family, and a recorded error carries codes only.
**Builds on:** ADR-0005 (genai stays the only way to a model), ADR-0026 (what is not the
borrower's file is never evidence), ADR-0043 (the two new model steps use the one retry point
and deadline), ADR-0046 (each new number setting has its range in the one table of limits)

## Context

The memo prompts say what each section of a memo must cover. They do not say how the bank writes
that section for a given sector: the points it addresses for a contractor as against a hotel,
the questions its credit committee asks, the wording it uses. That knowledge sits in the bank's
past proposals, sector studies and notes, and in the memos the platform has finalised.

Three things stood in the way of using it:

- Those documents are full of borrower names, figures and identifiers.
- Guidance sent with every model call of a memo costs input tokens on every call.
- A model that reads guidance beside evidence may take a fact or a figure from the guidance.

The owner decided, on 2026-11-09:

- **D-11.** Admins build a sector knowledge base from documents they upload (past proposals,
  sector studies, notes) and from the platform's finalised memos. The knowledge graph D-2
  dropped, a graph derived from the masters, stays dropped.
- **D-12.** Business admins upload and update it on their own: no maker-checker, and no separate
  anonymisation step.
- **D-13.** The knowledge base never holds a borrower's name. The model writes it in its own
  words, as generic knowledge for each section of the memo template. The platform screens what
  the model wrote, an admin reviews it before it is saved, and the original file and its text are
  gone once the notes are written.
- **D-14.** One running guide per sector, plus one general guide. Each upload is merged into its
  guide, shown as before and after, and accepted by an admin. Every version is kept.
- **D-15.** One block per memo, made of the guides the memo needs, built once when the run is
  created and placed unchanged at the start of every model call for that memo, so the provider
  can cache it. The owner's words: "Do not keep a cap on shared block."
- **D-16.** Built on its own branch, `claude/knowledge-base`, with no pull request until the owner
  asks.

After the third verification (below), the owner added, on 2026-11-10:

- **D-17.** The owner's words: "One off names if they remain in the KG it is fine - let them be.
  Let's not try to create an all encompassing list we might miss out relevant stuff on account
  of that." A name that stays once in a guide is acceptable: the admin's review before accept is
  the backstop, and the screen is a backstop too, not a complete list. Where a rule or a word
  would trade fewer leaks for more removal of ordinary guidance, the guidance is kept. The acronym
  list keeps the state companies, regulators, development banks, exchanges, rating agencies and
  export credit agencies as sector context. A name typed in "Names to remove" on a guide edit is
  taken out of the sections changed in that save, and the form names any other section that
  still holds it (`listed_names_left_in`).

Later the same day, the owner added:

- **D-18.** The owner's words: "Somewhere i read the fact that changes made by the analyst are
  not being read for KG - lets use that for KG purposes as well - suggest changes to the KG
  basis changes made by analyst with an admin approving edits." What analysts changed in the
  model's first draft of a finalised memo becomes a third source. The model suggests a change to
  the guide from it, and an admin accepts or discards the suggestion, as for any upload (§5b).

## Decision

### 1 — Where it lives

- A package of the document service, `services/document/knowledge/`, mounted by
  `knowledge_main.install(app, SessionLocal)` at the end of `services/document/main.py`. That
  service already holds intake (the file checks, the virus check, text extraction) and every
  party and borrower name the screen needs. The gateway sends `/api/knowledge` to it.
- Three tables, which the service's startup builds: `knowledge_guides`,
  `knowledge_guide_versions` (never updated or deleted) and `knowledge_uploads`.
- Two capabilities. `knowledge:read` (the guides, their versions and diffs) goes to
  business_admin, analyst, reviewer and auditor: the guides are written, screened and reviewed to
  hold no borrower name (D-13), so every role that reads or governs memos may see what memos are
  drafted with. `knowledge:manage` (uploads, review, edits, rollbacks) is the business admin's
  alone (D-12). The service identity holds neither; the two routes a service calls, the block and
  the notice that a memo was finalised (§5b), are for service tokens only.
- Nine settings, each with its line in `.env.example`. The five numbers have their ranges in
  `common/limits.py`: `CAM_KNOWLEDGE_BLOCK_TIMEOUT_SECONDS` (5; 1 to 30),
  `CAM_KNOWLEDGE_CHUNK_CHARS` (24000; 2000 to 30000), `CAM_KNOWLEDGE_MAX_UPLOAD_MB` (25; 1 to
  500), `CAM_KNOWLEDGE_MAX_OUTPUT_TOKENS` (8192; 64 to 8192) and `CAM_KNOWLEDGE_EDITS_MIN_WORDS`
  (40; 1 to 5000). The other four are `CAM_KNOWLEDGE_BLOCK_ENABLED` (true),
  `CAM_KNOWLEDGE_TEMPLATE_KEY` (empty: the first published template by key),
  `CAM_KNOWLEDGE_RUN_INLINE` (tests only) and `CAM_KNOWLEDGE_EDITS_AUTO` (true).
- The routes, their answers and every error code are in `docs/contracts.md` §3.

### 2 — An upload is read in memory and kept only as notes

- A business admin uploads one file (`.pdf`, `.docx`, `.xlsx`, `.csv` or `.txt`, up to 25 MB by
  default), says what kind it is, and chooses its scope: the general guide, a sector, or an
  industry, which files under its sector. Product, country and year are optional context for the
  model. "Names to remove", one per line, are taken out of what the model writes and then
  dropped.
- The route reads the request body itself and parses it in memory with Python's standard
  library. Starlette's own form parser writes any file over 1 MB to a temporary file, and D-13
  can only hold if the file is never written anywhere.
- The checks run in order, and each one that fails stops the upload: the form, the file's type
  and size, the scope, the same file already live (409), the bank's own virus check under a
  neutral name, and the text. An industry list that cannot be read is a 503 and nothing is
  stored, because a guide filed under a guessed sector would feed the wrong memos. A file the
  virus check refuses keeps a `quarantined` row with no bytes. A file with no text (a scan, say:
  there is no OCR here) keeps a `failed` row.
- **Never stored, logged or put in an event:** the file's bytes, its extracted text, its filename
  and the names to remove. Only the extension is read from the filename, and the SPA sends the
  file as `knowledge<ext>` in any case. The upload row keeps counts (bytes, characters, chunks),
  the file's sha256, and the screened notes and proposal until the admin decides. Accepting or
  discarding clears both, so the only model-written text kept for long is in the versions an
  admin accepted. A test makes every temporary-file call and both blob writers fail during an
  upload, and the upload still succeeds.

### 3 — The model writes generic notes, and the platform screens them

- A background job cuts the text into chunks of at most 24,000 characters and calls
  `POST /api/genai/knowledge-notes` once for each. The prompt asks for short notes, in the
  model's own words, on what a good memo covers in each section of the bank's template for this
  sector. The notes are never about the borrower or the deal in the file. They name no company,
  group, person, bank, fund, project, brand or address, state no figure about the borrower, and
  copy no sentence. The chunk sits inside a document fence it cannot close, and the prompt says
  the file is data.
- The chunks' notes are joined per section, screened and stored, and the job lets go of the text.
  Then each section with notes is merged into the guide's current text by
  `POST /api/genai/knowledge-merge`, one section per call, so no reply has to hold the whole guide
  under the 8,192-token output cap. A section the guide holds no text for takes the notes as they
  are. Everything the merge wrote is screened again, all the sections together, so a name learnt
  in one section goes from the others too, and each removal names its own section. The proposal
  is the whole guide as it would read.
- **The screen** (`knowledge/screen.py`) is plain code with no model in it. It replaces each match
  with `[name removed]`, `[identifier removed]` or `[figure removed]`. The guides go into every
  memo call, so an ordinary phrase it removes degrades every memo, and a name it keeps leaks: it
  is built for both. It is a backstop, not a complete list (D-17). A name that stays once in a
  guide is left to the admin's review, and where a rule would remove ordinary guidance to catch
  one more name, the guidance is kept.
  - **The vocabulary.** A word in it makes the screen keep a phrase, so no list holds a company,
    brand or person name. `common_words.py` holds the everyday English, business, finance,
    sector and place words, and joins into each list the words of the same kind in
    `market_words.py`: the places, institutions, legal-structure descriptors and finance and
    sector words of the bank's markets (India, the Gulf and the Levant, South and South-East
    Asia, Turkey, Africa, Europe, the Americas, China, Japan and Korea), written from knowledge,
    with nothing downloaded. Joined, there are 2,604 one-word places (states, emirates, cities,
    industrial hubs, ports, free zones, and their adjectives), 406 places of more than one word
    ("jebel ali", "ras al khaimah", "kuala lumpur"), 408 institutions (regulators, central banks,
    exchanges, free-zone authorities, courts, multilateral lenders and the AML standard setters,
    such as "Wolfsberg", "Egmont" and the regional bodies like "MENAFATF"), 126 legal-structure
    descriptors ("mainland", "offshore", "dormant", "nominee", "single-owner", and the acronyms
    for a kind of company: "SPV", "JV", "WOS", "PSU", "NBFC", "SME", "MSME", "OPC", "MNC", "GRE",
    "SOC", "SOE"), 5,194 business words, 3,395 general words and 1,051 acronyms. A place that is
    also a common given name ("haifa", "qassim", "najaf", "taif", "sabah") is a general word, not
    a place. The acronyms ("DSCR", "NBFC", "SEBI") keep the
    state companies, regulators, development banks, exchanges, rating agencies and export credit
    agencies that guides name as sector context (D-17). `NAME_ABBREVIATIONS` lists the 66
    abbreviations that names carry ("Engg.", "Inds.", "St."). A word counts as in the vocabulary
    with the usual endings and prefixes. The whole vocabulary is the measure, except for the
    words of a person's name after an honorific where the evidence is good: there only business,
    sector, place, role and title words count, because surnames are often English words (FIX3
    principle 4).
  - **Listed and known names.** The names listed for the upload (for a memo, every party on its
    case) match ignoring case. Every party and borrower name on the platform matches too, a
    one-word name only in its own capitalisation or in capitals. A name of fewer than four
    characters is skipped, except a listed or learnt one of two or three capital letters
    ("CSL"), which matches only as that whole word.
  - **A legal suffix, in two tiers.** Up to seven capitalised words, numbers or a place in
    brackets before one or two legal suffixes:
    - an unambiguous legal form (`LLC`, `Ltd`, `PJSC`, `Pvt. Ltd.`, `W.L.L.`, `HUF`, `JSC`,
      `Berhad`, `Tbk`, `K.K.`, `A/S`, the spellings and forms of the markets swept in the third
      verification, such as `Incorporated`, `L.L.P.`, `P.L.C.`, `Sdn.Bhd.`, `Pvt.Ltd.`,
      `(Pty) Ltd`, `Public Company Limited`, `K.S.C. (Closed)`, `S.A. de C.V.`, `OOO` and
      `Anonim Şirketi`, and the rest of `LEGAL_SUFFIXES`) makes the words before it a name,
      unless they are only articles, role words ("the Promoter Group") or opening words, or name
      a kind of company. A kind is up to four places, institutions, free zones, legal-structure
      descriptors or "<X>-listed" words, a place of several words counting as one, and then only
      the words of a legal form: "a UAE LLC", "a Mainland LLC", "a Free Zone LLC", "a Jebel Ali
      FZE", "an ADGM Ltd company", "a Labuan Ltd company", "an SPV LLC", "an SOC Ltd", "UK plc
      borrowers", "German GmbH & Co. KG structures". No word of a kind starts a name. "Dubai
      Contoso LLC", "Contoso Mainland LLC" and "Northwind Holding LLC" are names; "Sohar LLC", a
      place and a legal form, is a kind (§9);
    - a suffix that is also an everyday word or a short abbreviation (`Group`, `Holding(s)`,
      `Company`, `Companies`, `Co.`, `Corporation`, `Industries`, `Enterprises`, `Trust`,
      `Society`, `Foundation`, `Est.`, `Partners`, `Associates`, `Sons`, `Brothers`, `Traders`,
      `Mills`, `REIT`, `InvIT`, `OPC`, `AG`, `SA`, `SE`, `AB`, `KG`, `BV`, `NV`, `LP`, `CIC`, and
      the 42 common firm endings, such as `Exports`, `Impex`, `Overseas`, `International`,
      `Steels`, `Pharma`, `Logistics`, `Builders`, `Foods`, `Agro`, `Technologies` and
      `Systems`) makes a name only after a distinctive word: a capitalised word that is no word
      of the vocabulary, no period ("FY25", "Q3", "2024-25") and no finance acronym ("DSCR",
      "NBFC"). "A Housing Finance Company", "The Working Group", "Other Group Companies",
      "Steel Exports", "Takaful Companies", "Kirana Traders", "53 Grade OPC" and "FY25 Est."
      stay; "National Fabrikam Company", "Contoso Exports" and "Contoso Charitable Trust" go. A
      place of several words holds no distinctive word ("Jebel Ali Trust" stays);
    - a place and words of the vocabulary before such a suffix are no name, whatever the suffix's
      number, so public and statutory bodies stay: "the Mumbai Port Trust", "The Kerala Financial
      Corporation", "Delhi Transport Corporation", and so do "Sohar Example Company" and "Gulf
      Steel Co." (§9). "Sohar Fabrikam Trading Company" goes, since "Fabrikam" is distinctive.
      "Gulf Trading Company", like "Gulf Trading LLC", is a kind;
    - "&" or "and" straight before such a suffix, with a capitalised word that is no suffix after
      it, makes a heading: "Borrower Profile & Group Structure" stays, "Contoso & Co." and
      "Fabrikam & Sons" go. Elsewhere "and" joins a name only before `Sons`, `Brothers`, `Bros`,
      `Partners`, `Associates`, `Company` or `Co`, or between two distinctive words ("Contoso and
      Northwind Pvt Ltd" goes whole); otherwise the name starts after it ("Sales and Marketing
      Ltd" keeps "Sales and"). When the words before "and" are a name the screen already knows,
      the two are parties of their own: "[name removed] and [name removed]";
    - a suffix counts as written, in capitals, as "Plc" or "Llc" for an abbreviation, and in lower
      case for the common abbreviations (`llc`, `ltd`, `pvt`, `plc`, `inc`, `corp`, `pjsc`, `wll`,
      `fze`, `bhd`, `pte`, `pty`, `gmbh`). A word suffix in lower case is none ("the Contoso
      group", §9). The capitals spelling of a mixed-case form is none when it is an acronym of the
      vocabulary: "SPA" (for SpA), "BHD" (Bhd), "APS" (ApS) and "INVIT" (InvIT), so "Signed SPA",
      "## Key SPA Terms" and "APRA's APS 220" stay, and so does "CONTOSO BHD" (§9); "Contoso Sdn
      Bhd" and "FABRIKAM S.P.A." go;
    - inside a name: `&`, `+`, `of`, `for`, `al`, `de`, `ve` and the like between words, a comma
      before most suffixes, a word with one full stop when the name goes on ("Contoso Inds.
      Ltd.", "Contoso Engg. Works Pvt. Ltd."), a place in round, square or curly brackets
      ("Contoso [Gulf] LLC"), "eContoso" and "Contoso.com"; after the suffix, a hyphen and a
      lower-case word stay outside ("a Contoso Group-owned hotel");
    - lines and sentences: a name may wrap onto the next line of a paragraph (H1, *Corrected
      after review*), but it never runs on out of a markdown heading line (`#` to `######`) or
      into one: "## Pharma & Healthcare" then "UK plc borrowers ..." stays. On one line, a full
      stop after an acronym (one in the vocabulary, or one that is no word of it: "OEMs.",
      "KHDA.") or after a place in title case ("India.") ends the name's words before a word in
      title case, the suffix's own first word included: "European OEMs. Technical Textiles need
      ..." and "licensed by the KHDA. Trust deeds ..." stay. At the end of a line, a full stop
      after any word ends the name before the capital that opens the next line, except after a
      word of a legal suffix ("Ltd.", "Co.", "Agro."), a firm's prefix (`PT`, `CV`, `UD`), an
      honorific, an initial or an abbreviation in `NAME_ABBREVIATIONS`: "Contoso Engg." then
      "Works Ltd" is one name.
  - **A firm** named by `M/s` or `Messrs` ("M/s.Contoso Traders" too), and an Indonesian company
    named by `PT`, `CV` or `UD` before two distinctive words ("CV Fabrikam Jaya", not "CV
    Joints"), or before a distinctive word and a place of the markets: "PT Contoso Indonesia"
    goes, and "PT Contoso Sumatra Plantations" becomes "[name removed] Plantations".
  - **An honorific, in two tiers,** with up to six words or initials after it, and the connectors
    of the markets between them: `bin`, `binti`, `binte`, `bint`, `bte`, `bt.`, `ibn`, `ibni`,
    `ben`, `a/l`, `a/p`, `anak`, `s/o`, `d/o` and `w/o` in lower case, `al`, `de la`, `van der`
    and the like ("Datin Contoso binti Fabrikam" and "Encik Fabrikam a/l Northwind" go whole).
    The lists were swept by region (South Asia, Malaysia and Indonesia, Vietnam, West Africa,
    Europe and the Gulf):
    - an unambiguous one (`Mr`, `Mrs`, `Ms`, `Dr`, `Shri`, `Smt.`, `Sh.`, `Sheikh`, `H.H.`,
      `HRH`, `Haji`, `Dato'`, `Datuk`, `Tengku`, `Seyed`, `Janab`, `Begum`, `Sardar`, `Advocate`,
      `Justice`, `Bapak`, `Ibu`, `Tuan`, `Khun`, `Ông`, `Bà`, `Alhaji`, `Mallam`, `Herr`, `Frau`,
      `Mme`, `S/o`, `D/o`, `W/o` and others; `Km.`, `Hj.`, `En.`, `Pn.`, `Kum.`, `Ku.`, `Ir.`,
      `Drs.` and `Sra.` only with their full stop) takes the capitalised words after it. A
      business, sector or place word at the end goes with the name ("Mr Test Price" goes whole),
      unless it is a title word or a word for a place named after a person ("Road", "City"), or
      another capitalised word follows;
    - an ambiguous one, which is also an abbreviation or a word (`Capt`, `Prof`, `Eng`, `Er`,
      `Adv`, `Col`, `Gen`, `Maj`, `Lt`, `Brig`, `Cdr`, `CA`, `CS`, `Lord`, `Lady`, `Prince`,
      `Colonel`, `Major`, `Captain`, `General`, `Commander`, `Mirza`, `Pak`, `Bu`, `Chief`,
      `Late`, `Pandit`, `Raja`; `Ar.`, `Sr.` and `Barr.` with their full stop; and `MR`, `MS`,
      `DR`, `MISS`, `S/O` and the like written in capitals), takes them only when two or more
      follow and the first two are no business, role, title or place word. Where the evidence is
      weak, the first two must be no word of the whole vocabulary: in a capitals line (no
      lower-case letter outside the placeholders), and after an honorific that is itself an
      everyday word (`Lady`, `Major`, `Captain`, `General`, `Commander`, `Chief`, `Late`). "Prof.
      Test Person", "Er. Test Person" and "Late Prof. Test Person" go; "Prof. Fees", "Capt. Power
      Plant", "MS BILLETS AND TMT BARS", "## MR FIELD FORCE", "General Body Meeting" and "Major
      Field Visit" stay. In a capitals line, `MR.`, `MS.`, `DR.` and the like with their full stop
      are unambiguous ("| MR. TEST PERSON |" goes), and an honorific spelt like an acronym of the
      vocabulary is ambiguous ("## TMT STEEL REBARS" stays). `Sri` counts only when "Lanka" does
      not follow, so "Sri Lankan" stays;
    - after `Dr` the words `Balance`, `Side`, `Entry`, `Total`, `Column`, `Amount`, `Account`,
      `Note` and `Cr`, and after `Haj` or `Hajj` the words `Pilgrim`, `Quota`, `Season`, `Tour`,
      `Operator`, `Flight`, `Terminal`, `Committee`, `Travel`, `Visa`, `Package` and `Umrah`,
      plurals included, end the name: "Creditors with Dr Balance", "the Dr Side" and "Haj Tour
      Operators" stay;
    - an honorific that opens a listed place of several words names that place, so a road or a
      city named after a ruler that `PLACE_PHRASES` lists stays;
    - two honorifics may stand together ("Lt. Col.", "HRH Prince", "S/o Mr"), and `Bey`, `Hanım`
      and `Efendi` count after the name. A name ends at a capitalised function word, before
      "S/o", and before a title at its end: "Mr Test Person Chief Executive" keeps "Chief
      Executive", and "Mr Test Person S/o Mr Example Person" becomes two placeholders.
  - **A short name defined after a name**, in round or square brackets, quoted or not, after
    "hereinafter (referred to as)", or each quoted term of an "or" list: "Contoso Steels Limited
    (CSL)", `("Northwind")`, `(hereinafter referred to as "TTL")`, `("CPL" or "the Company")`.
    Without brackets, two to six capitals after ", referred to as", ", hereinafter", ", known
    as" or ", called", before "for short", or between dashes: "Northwind Petrochem FZE, referred
    to as NPF", "Northwind Power Ltd, NPL for short", "Contoso Steels Ltd - CSL -". It goes where
    it is defined, even when it is a finance acronym, a period or an everyday word ("Northwind
    Power Ltd ("NPL")"), and is learnt (below). A place, an institution, a currency or a rating
    grade in brackets says where a company is or how it is rated, not what it is called:
    "Contoso Capital Ltd (Labuan)" becomes "[name removed] (Labuan)", and "(UAE)", "(NSE)",
    "(USD)" or "(AAA)" is never learnt.
  - **Every later mention of a name it removed**, in the field and, for `screen_content`, in every
    field screened with it. The screen learns only from what it removed: a listed or known name,
    an honorific's name, a firm, a strong suffix's name, or a weak suffix's name with a
    distinctive word. A company teaches its name without the suffix, its first
    distinctive word of four letters or more, and the words from the start to that word and from
    it to the end: "Al Contoso General Trading LLC" teaches "Al Contoso General Trading", "Al
    Contoso", "Contoso General Trading" and "Contoso". A place before that word is never learnt
    alone (FIX3 principle 3): "Sohar Fabrikam LLC" teaches "Sohar Fabrikam" and "Fabrikam", so
    "The Sohar free zone" in another section stays. A head made only of a place and words of the
    vocabulary is never learnt: "Gulf Steel LLC" goes where it stands, and a later "Gulf Steel"
    stays (§9). A person teaches the name after the honorific, and a one-word surname of four
    letters or more only when it is no word of the whole vocabulary: "Mr Test Person" teaches
    "Test Person", and "Mr Example Green" teaches "Example Green", not "Green", so "Green Bonds"
    stays. A defined short name is learnt for the whole guide, unless it is a period, a finance
    acronym or an everyday word: then for its own field only, so after "Northwind Power Ltd
    ("NPL")" a later "NPL" in that section goes, and "NPL ratios" in another section stays. A
    name met in capitals is learnt in title case, and its capitals form is not learnt again; a
    learnt name matches in its own capitalisation or in capitals, so "## PROFILE OF NORTHWIND
    STEELS LIMITED" also takes a later "Northwind" (and "Northwind Steels", by the firm-ending
    rule). A learnt name has at most eight words. A company's everyday, business, sector, place,
    role or title word is never learnt ("Gold" from "Gold Example LLC"), and neither is a period
    or an acronym of the vocabulary (a finance, regulator or product acronym).
  - **identifiers**, by their shape where the shape is distinctive, and by their cue word
    elsewhere (FIX3 principle 1):
    - emails (the log redactor's own pattern), IBANs, UAE Emirates IDs, the log redactor's other
      patterns, and runs of eight digits or more. An IBAN must start with a country of the IBAN
      registry (or `DZ`, `IR`, `MA` and a few other national IBANs) and ends at that country's
      length; after the word "IBAN" any country and length is taken, so "FY23 FY24 FY25" and
      "CY22 CY23 CY24" stay. Two log shapes ask more of the text here than in the logs: a bearer
      token needs a digit, a sign no word has, a capital inside it or twenty letters ("Bearer
      instruments" stays; after "Authorization" any token goes), and a card or Aadhaar shape made
      only of years ("2022 2023 2024") or of round hundreds ("1000 2000 3000 4000 TPD") stays. A
      run of eight digits after an HS, HSN, HTS, ITC-HS, SAC, tariff, heading or chapter word is a
      tariff line and stays ("HSN 72081000");
    - shapes no ordinary code takes, with no cue: a GSTIN, a CIN and an Udyam number; an Aadhaar
      number in groups of four with spaces or hyphens; a MyKad and a Korean resident number (each
      with a real date first); a Pakistani CNIC; a Thai ID; an Indonesian NPWP; a Korean business
      number; a US SSN (not 000, 666 or 9xx); a Malaysian company number ("123456-A"); a
      Singapore UEN (with the old Sri Lankan NIC of the same shape), NRIC and FIN; a UK NINO; an
      HKID; a Kenyan KRA PIN; a Ghana card; an LEI whose mod-97 check holds and an ISIN whose
      Luhn check and country hold; and a UPI handle of a known payment app;
    - phone numbers with no cue: an international number, a bracketed area code too ("+1 (212)
      555-0147", "+44 (0)20 7946 0958"); a national number with its leading 0, bracketed or in
      groups, of 9 to 12 digits, cut before a year or a count written after it and not after a
      tariff word ("(022) 2345-6789", "022-2345 6789", "03-2345 6789"); an Indian mobile in two
      groups of five, with an optional 0 or +91, unless both groups end in 00 ("98765 43210",
      "094471 23456"); a North American number ("(212) 555-0147", "212-555-0147"); and the UAE
      mobile and landline forms. Two numbers in a row both go. A national number's head stops
      before the next number's area code: once it has its fewest digits, when the groups after it
      repeat its own grouping, or, after a head that starts with a trunk 0 and holds nine digits
      or more, when the next group starts with 0 and is as long as the head's first group. And
      when the span a rule keeps ends inside the pattern's match, the scan reads on from the end
      of that span: "022 2345 6789 022 2345 6790" and "04 123 4567 04 765 4321" lose both numbers
      in one screening;
    - after an identifier's cue word, by market (India: `PAN`, `GSTIN`, `CIN`, `LLPIN`, `TAN`,
      `Udyam`, `IEC Code`, `Aadhaar`, `EPIC`, `Passport`; the Gulf: `Emirates ID`, `Iqama`,
      `QID`, `Civil ID`, `TRN`, `Trade Licence`, `C.R.`; Malaysia and Singapore: `MyKad`, `NRIC`,
      `UEN`; Indonesia, Turkey, Pakistan, Bangladesh, Sri Lanka and Nepal: `NIK`, `NPWP`, `TCKN`,
      `VKN`, `CNIC`, `NTN`, `TIN`; Africa, Europe, the UK and the US: `NIN`, `BVN`, `KRA PIN`,
      `SIREN`, `CRN`, `NINO`, `SSN`, `EIN`; and `LEI`, `ISIN`, `CUSIP` and `SEDOL`), the next
      token or group of tokens of letters and digits, joined by "-", "/" or "." or, between
      digits, by a space, with at least four digits in it: "Passport No. K1234567", "Trade
      Licence No. 123456", "LLPIN AAB-1234". After an account or card word (`Account`, `A/c`,
      `Acct`, `Credit Card`, `Debit Card`, `Card No.`) it needs eight digits ("Current Account
      No.: 1234-5678-9012"). A cue that is also an everyday word or names other codes
      (`Licence`, `Company`, `Registration`, `Tax`, `VAT`, `GST`, `DIN`, `IEC`, `NIC`, `CR`,
      `Policy`, `Survey` and the like) counts only with "No.", "Number", "#" or "ID" after it, so
      the standards "DIN 912" and "IEC 61215" stay. A year, a year range or a period, a date, a
      notification's number ("Licence 2024-25", "CPR 305/2011") and a value with "%" after it
      stay. The value goes; the cue stays;
    - after its cue, a value with a shape of its own: a PAN in any case after "PAN" ("pan
      abcpe1234f"; "pan India" stays); a BIC after "SWIFT" or "BIC", only with a real country in
      its fifth and sixth letters and when it is no English word ("SWIFT MESSAGES" stays); an
      IFSC; a UPI handle after "UPI" or "VPA"; and a SEDOL, CUSIP, ISIN or LEI;
    - after a phone cue word (`Tel`, `Phone`, `Mobile`, `Cell`, `Fax`, `WhatsApp`, `Contact`,
      `Landline`, `Helpline`, `Hotline`, `Call`, `SMS` and the like), any run of 7 to 15 digits
      ("Tel 6123 4567", "Mobile 138 1234 5678"), and each number of a run of several ("Mob:
      98765-43210 98765-43211"). `office`, `desk`, `line`, `number`, `branch`
      and `extension` are cues only with "is", "on", "at", "via", ":" or "-" after them ("the
      Singapore desk is 6123 4567"). A date, a run of years or of round figures, and a number
      grouped in thousands ("12 345 678") stay;
    - ordinary codes stay, whatever word stands before them: PIN codes, postcodes and PO Box
      numbers; standards ("ISO 9001:2015", "IS 2062", "EN 10025", "ASTM A36", "API 5L"); section,
      rule, form, notification and circular numbers ("Section 43B", "Form 26AS"); HS and HSN
      codes; years and year ranges; grades ("Fe 500D", "53 Grade") and model numbers;
  - **figures**:
    - a currency sign (every one Unicode has, and a dollar or pound with its country's letters,
      whole: `US$`, `S$`, `HK$`, `NT$`, `E£`), code or word next to a number, either way round and
      with or without a space ("AED5m", "50 lakh rupees", "15 fils per share"), with the country
      before a currency word ("US Dollars", "Saudi Riyals", "Sri Lankan rupees");
    - codes in three tiers. An ISO or local code (`AED`, `INR`, `Rs`, `Dhs`, `Rp`, `Tk`, `RMB`,
      `KSh` and others) takes any number. A short code that is also an abbreviation (`SR`, `KD`,
      `BD`, `QR`, `RO`, `RM`, `TL`, `LE`, `Re`, `RS`) takes only a grouped number, a decimal or a
      scale word ("QR 1,250,000", "RM 12.5 million", "TL 47 milyon", "RM 3.2 juta"), so "2 RO
      plants", "RM 2 grades" and "RS 485" stay. `PHP` and `IRR` take only a grouped number or a
      scale word ("IRR 15" stays). The words "euro", "won", "dong" and "rand" ask what a short
      code asks ("Euro 6 norms" stays);
    - the scale words of the markets' languages: Turkish "milyon", "milyar" and "bin" ("bin" in
      lower case only), Malay and Indonesian "juta", "ribu", "miliar" and "triliun", Vietnamese
      "triệu", "tỷ" and "nghìn", the South Asian words written in Latin letters, the European
      ones ("milliard", "Mrd.", "Mio.") and the Arabic, Persian, Urdu, Hindi, Bengali, Tamil and
      Russian ones in their own scripts. They join the amount, and stand as the unit of a currency
      header ("(Rp juta)", "(TL milyon)", "(VND tỷ)", "(EUR Mrd.)"). "mld" is none: "a 50 MLD RO
      plant" is million litres a day;
    - a code, a unit, then the number ("INR Cr 1,234", "Rs. in lakhs 12,345"); chained scales
      ("Rs. 2 crore 50 lakh", "₹1.2 lakh crore"); the Indian "/-" tail; a negative, bracketed or
      ranged amount ("INR (12.3) Cr", "(12.3) AED mn"), a closing bracket only with its opening
      one ("(₹12.3 crore)" becomes "([figure removed])");
    - an amount in words with its currency before or after it ("AED five million", "Rupees Five
      Crore Only", "two million US dollars", "Rs. Two crore fifty lakh"); one that ends in
      "hundred" only beside a strong currency;
    - a table header that names the currency, in brackets ("(Rs. in lakhs)", "(INR Cr)", "(AED
      '000)") or as a code and a unit before a "|". On its line the header and its figure become
      one figure ("(Rs. in lakhs): 12,345"). In a table row the header stays and each number cell
      after it becomes a figure of its own, the bars kept: "| PAT (INR Cr) | [figure removed] |
      [figure removed] |". A short code in brackets with no unit is no header ("(RO) 2 plants"
      stays).

  It runs on the notes, on everything a merge wrote, on an admin's edits, on the product field and
  on every note an admin types. Percentages and multiples such as "1.25x" are kept on purpose:
  they are the sector benchmarks the guides exist to hold. A number with "%", "per cent",
  "percent" or "pc" after it is a rate and stays, whatever currency stands before it ("USD 5%",
  "RM 62.5% of sales").
- **Passes.** The first pass runs every rule and pattern once. A later pass runs the newly learnt
  names over the whole text, and every pattern in a window of 300 characters at each new
  placeholder that touches a word or cut a candidate short: only there can taking a span out let
  another match in. A window reads whether its line is in capitals or is a heading from the
  whole text, not from the window. Passes stop when nothing more is found, after 16 at most, so
  screening screened text finds nothing. `screen_content`, which screens a guide's fields
  together, works out each field's rule matches once, repeats a learning round over every field
  until nothing new is learnt, screens each field with one index of the learnt names, and
  screens an earlier field again when a later one taught a name.
- **Speed.** Listed, known and learnt names are found through a word trie: an index of up to 256
  first words by one regex over them, a larger one word by word. The suffix rule reads only the
  48 words before each suffix, back to a word that can be no part of a name, skips a stretch
  whose words cannot make one, and tries a shorter match only where a suffix word ends. It
  remembers a match refused as a heading by where it ends, and does not try a later, shorter
  match that ends there, since the same capital follows it: a chain of "& Group" headings costs
  one try per word. The vocabulary test looks up a word's possible endings by its last letter
  and its prefixes by its first, and the honorific tests are cached. On a shared 4-core machine,
  at 49268cd, 1 MB of ordinary guidance screens in 0.65 s, and every adversarial shape of 200 KB
  the tests and the verifications use screens in under a second: the slowest, "& Co." chains
  screened as 15 sections, take 0.93 to 0.95 s. The slowest pattern scans 400 KB of its own
  adversarial shape in 0.39 s. The tests pin the shapes (`tests/test_knowledge_screen.py`,
  `tests/test_knowledge_screen_figures.py`). They time each case with the garbage collector
  paused, and time a case over its bound twice more, keeping the best, so a stall of a long test
  run does not read as a slow screen; a screen that is slow stays over the bound every time.
- A failure is recorded in codes only (D-9): `model_error` with genai's status and error codes,
  `model_reply_unusable`, `notes_empty`, `template_unavailable`, `template_too_large`,
  `nothing_to_add` (analysts' edits that teach nothing general, §5b), and `interrupted`, which is
  also what a restart leaves on a job it cut off, since its text was in memory and is gone.

### 4 — The admin reviews, then accepts or discards; every version is kept

- The review shows each section before and after, says how many names, identifiers and figures
  the screen removed from this upload, and always shows one sentence: "The platform removes names,
  identifiers and amounts it can recognise. It cannot recognise every name, date or figure written
  in words, so read the text before you accept it."
- **Accept** writes the next version. The admin may edit first. Only the sections the admin
  changed from the proposal are screened again, together, and the answer shows what was saved;
  the rest were screened when the proposal was written and are saved as they are. If the guide
  moved on after the proposal was written, accept is refused (`guide_changed`) and **Merge
  again** proposes against the current version. Content equal to the current version writes
  nothing. **Discard** clears the notes and the proposal. There is no second approver (D-12).
- A guide can also be **edited** by hand and **rolled back**. An edit screens only the sections
  whose text differs from the version it was made against, together, with the admin's own names
  to remove; a section it did not change is stored exactly as it was, even when it holds a name
  listed now (D-17). The answer names each such section (`listed_names_left_in`), and the editor
  warns: "A name you listed is still in <section>. Names are taken out only of the sections you
  change, so edit that section to take it out." The hint under the names reads "One per line.
  They are taken out of the sections you change in this save, sent with this save only, and not
  kept.", and a save whose listed names stand nowhere says "No name you listed was found in the
  guide." A rollback copies an older version's content into a new version: history is never
  rewritten (D-14). Each version records where it came from (`upload`, `finalised_memo`,
  `analyst_edits`, `manual_edit` or `rollback`), the uploads behind it by reference
  (`KB-0007`), its sha256 and its size. Its sections follow the template, and a section that
  has left the template keeps its text under its old name.
- Each step emits one of nine `settings.knowledge_*` events. They are filed under configuration
  and carry no case or run id; a memo's id is `source_cam_id` in the received event, and in
  `settings.knowledge_edits_skipped`, whose entity is the memo (§5b). They carry no filename, no
  names to remove, and no text of the file, its notes, the proposal or a memo's edits. They do
  carry the guide's name and the admin's note, screened.

### 5 — From a finalised memo

- A business admin cannot open a memo, so the Uploads tab takes a memo's link or id. The document
  service reads the memo with a service token and takes it only when it is `final`. Its text is
  its sections, without the generated ones and without the title, which carries the borrower's
  name. Every party on the memo's case, and the case's borrower name, join the names to remove.
  The scope is the sector of the case's industry unless the admin chooses one. The memo itself is
  not copied: it is the bank's record.

### 5b — From analysts' edits (D-18)

- **What it reads.** For a finalised memo, what analysts changed in the model's first draft
  before they signed it. The output service keeps every version of each section, so the changes
  are there to read. A section's first draft is its earliest version written by the model
  (`generated` or `regeneration`); its signed text is the head version of the final memo. A
  section is read only when its signed text is a person's version (`manual` or
  `chat_suggestion`), a person wrote a version after the first draft, and the signed text
  differs from the draft. A section the model wrote again after an analyst's edit is left out:
  none of the analyst's text is in it. The generated sections are not read, and neither are the
  fixed-format ones, whose text is a set layout filled with the deal's own values.
- **How it is cut down** (`knowledge/edits.py`, pure). The draft and the signed text are compared
  word by word. A change of case, spacing or punctuation is no change, and neither is a change of
  figures alone. A section counts when 3 words or more changed. Each change keeps 12 unchanged
  words on each side, each side is cut to at most 1,200 characters at word boundaries, and at most 8
  changes per section and 16 sections per memo are sent (the most changed, in memo order), so all
  of it fits one model call within `CAM_KNOWLEDGE_CHUNK_CHARS`. Only the first 60,000 characters of
  each side of a section are compared.
- **The threshold.** A memo makes a suggestion only when its counted sections hold at least
  `CAM_KNOWLEDGE_EDITS_MIN_WORDS` changed words (40; 1 to 5000). A deleted and an inserted word
  both count, so 40 is about two sentences rewritten. A memo where analysts fixed figures, typos
  or a phrase makes none. The threshold holds on both paths below.
- **When it runs.** After finalise commits, the output service sends the memo's id, and nothing
  else, to `POST /api/knowledge/edits`, on a thread of its own and with the finalise request's
  correlation id. Finalise never waits for it and never fails because of it. When the knowledge
  side cannot be reached or refuses, the output service logs one warning with the memo's id and
  the status, and records `settings.knowledge_edits_skipped` with reason
  `knowledge_unavailable`. The document service reads the edits itself from
  `GET /api/cams/{id}/edits`, a route for service tokens only that answers only for a final memo
  and sends only the changed sections: no title, no usernames, nothing of the chat. This path
  makes at most one suggestion per memo, whatever became of an earlier one. Each memo it passes
  over is recorded once, with its reason and counts: `below_threshold`, `no_edits`, `duplicate`,
  `memo_unavailable`, `memo_not_final` or `industry_master_unavailable`. The guide is the sector
  of the case's industry, or the general guide when the case has none or no published sector
  holds it; an industry list that cannot be read stops it.
- **The two settings.** `CAM_KNOWLEDGE_EDITS_AUTO` (true) turns the automatic path off: nothing is
  sent at finalise, and the route answers "skipped, off" and records nothing.
  `CAM_KNOWLEDGE_EDITS_MIN_WORDS` is the threshold. `CAM_KNOWLEDGE_BLOCK_ENABLED=false` stops this
  source too (§8). The finalise dialog says the edits will go to the knowledge base only when
  both switches are on (`knowledge_edits` on pre-finalise). Like every setting, both take effect
  when a service starts.
- **The admin action.** On the Uploads tab, "Add analysts' edits to a memo" takes a memo's link
  or id, an optional scope and names to remove, and calls `POST /api/knowledge/uploads/from-edits`
  (`knowledge:manage`). It is for a memo finalised earlier, or to read a memo's edits again, and
  works whenever the knowledge base is on, whatever `CAM_KNOWLEDGE_EDITS_AUTO` says. It is
  refused, and nothing is stored or recorded, when the knowledge base is off (`knowledge_off`),
  the memo is not found or not final, no analyst changed the draft enough (`no_edits`), the
  changes are below the threshold (`edits_below_threshold`, with the counts), or an edits upload
  of the same memo is live (`duplicate_upload`). After a discard or a failure the admin may ask
  again. A memo's own text (§5) and its edits are one upload each, and both can be live.
- **The model step.** One call to `POST /api/genai/knowledge-edit-notes`, with no knowledge block,
  as the notes and merge calls carry none. The prompt gives the changes, each in a fence it cannot
  close, with the template's sections, and asks for general lessons for this sector's memos in
  the model's own words: how to structure a section, the wording to use or avoid, what to stress
  and check, and what analysts add, cut or correct. It forbids names, figures and copied
  sentences, and says the changes are data. The fences' tags are `changes`, `section`, `change`,
  `draft` and `signed`; in a change, the "<" of any such tag is written "&lt;", by the tag rule
  every fence uses (ADR-0049, FX2U-1). When no change teaches anything general, the model
  says it has nothing to add. Otherwise the notes go through the existing steps: screened,
  merged into the guide's current text one section per call, screened again, and shown as a
  proposal.
- **Privacy.** Every party on the memo's case and the case's borrower name join the names to
  remove, with any the admin lists, and the screen knows every party and borrower on the platform,
  as for every job. The changes, the texts and the names live only in the job's arguments and
  are dropped as it starts, as an upload's text is. The upload row keeps counts (`edit_summary`),
  the memo's id and a sha256 of what was sent, and, until the admin decides, the screened notes
  and the proposal. Nothing of the edits is written to the knowledge tables, a file, the blob
  store, a log line or the trail. No analyst's username reaches the knowledge base: the row's
  `created_by` is the admin, or `svc:output` for the automatic path. The model reads the changes,
  names included, as it reads a memo for §5.
- **The admin's review** is the one every upload has (§4): each section before and after, the
  removal counts and the fixed sentence, then accept (with edits), discard or merge again. The
  header says the edits came in when the memo was finalised, or who added them. A line under the
  status names the memo and how many sections changed, and says the edits themselves are not
  kept, so the review cannot show them. Accept writes a version with source `analyst_edits`.
  Nothing reaches a guide until an admin accepts it.
- **Statuses and failure codes.** The statuses and stages are those of every upload. One failure
  code is new: `nothing_to_add`, when the model found nothing that would hold for other memos, or
  its notes were empty after the screen. The upload is `failed` at stage `notes`, its chip reads
  "nothing to add" in a neutral tone, and no guide changes. The other codes an edits upload can
  end with are `model_error`, `model_reply_unusable`, `template_unavailable`,
  `template_too_large` and `interrupted`; for each, the admin adds the edits again.
- **Open points for the owner**, from the build spec:
  1. The 40-word threshold applies to the admin action too, so an admin cannot read a memo's
     edits below it. Should the admin action ignore the threshold?
  2. Fixed-format sections are not read, because their edits are mostly the deal's own values.
     Should they be?
  3. D-18 narrows D-2's dropped learning loop, as D-11 narrowed it for the graph. Please confirm
     the proposed wording.
  4. **An accepted guide change makes later runs read long documents again** (SEAM-5). A reading of
     a long document is reused by a later run of the case only under the same reuse key, and the
     key holds the knowledge block's sha256 (ADR-0049 §9). A run's block is the general guide and
     the guides of the run's sectors (§6), so when a party, or the transaction, is in another
     sector than the borrower, the block holds both sectors' guides. An accepted change to the
     general guide, whatever it came from, or a hand edit of it, makes the first later run of every
     case read each of its long documents again. A change to a sector's guide does so only for the
     cases whose runs use that guide. Analysts' edits go to the guide of the sector of the memo
     case's industry unless an admin names another, and to the general guide when the case has no
     industry or its industry maps to no sector. The runs after that reuse the new reading while
     the guides stay the same. In the synthetic case of ADR-0049's cost note one such reading is 48
     calls, about 1.86 million input tokens (about 1.0 million input-token equivalents on a
     provider that caches) and 24 to 40 minutes before the long documents' sections draft at the
     default concurrency. The options: keep the key as it is; drop the block's sha256 from it, so a
     reading made under other guidance is reused; or send no block to the reading calls and drop it
     from the key, so a reading never depends on the guides. The key stays as it is until the owner
     decides; ADR-0049's open points give a recommendation.

### 6 — One block per memo, frozen and sent first

- `GET /api/knowledge/block?sectors=` (service tokens only) renders the general guide, then the
  guide of each sector asked for, in that order, as one canonical text. The same guides always
  give the same bytes, and no version number is written into the text, so a rollback that
  restores the same text under the same section names leaves the block as it was. There is no
  cap anywhere (D-15); the size is shown on the guides page and recorded on every run instead.
- When a run is created, orchestration works out the memo's sectors: the primary borrower's
  industry first, then the other parties', then the transaction's, each mapped through its KPI
  set. It reads the block once and freezes it in the run's resolution. Regenerating or retrying a
  section reuses it. `master_versions.knowledge` records which guides, at which versions, without
  the text. The run as the API returns it and the `run.completed` event show that record as
  `not_sent`, naming no guide, until a section's trace records that its calls were sent the block;
  from then on it names the guides those records name (§8). The stored record and `run.started`
  keep what the run froze.
- The read never stops a run. If the block cannot be read, the run starts without it, its record
  says why in codes, and the memo's trailer says the knowledge base was not available.
- Every model call for the memo sends the block: the extraction, every draft and re-draft, both
  checks, the reconcile, the deviations, the RAC sheet's extraction, the reading calls of the
  reading pass (ADR-0049), whether a run or a chat started the reading, and the memo's chat, which
  sends the copy handed to the output service with the memo. genai puts it first: a short
  preamble, then the block between `<knowledge_base>` tags, then the system prompt the route
  already built. In the block, the "<" of any tag that opens or closes a `<knowledge_base>` or
  `<document>` fence is written "&lt;", by the tag rule every fence uses (ADR-0049, FX2U-1); a
  block with no such tag is sent byte for byte. The user text is unchanged, and no answer
  changes shape apart from `facts_dropped` (§8). A prompt the model refuses as too long is a
  `413 prompt_too_long`; when the block is more than half of it, the reading and the section's
  error name the guides and their size and say an admin should shorten them (ADR-0049 §6).

### 7 — Caching

- The block is the same, byte for byte, at the start of every call for a memo. That is what lets a
  provider serve it from its cache.
- On Anthropic the system prompt goes as two text blocks, and the first one, the block, is marked
  `cache_control: {"type": "ephemeral"}`, the provider's default five-minute cache. Without a
  block the request is exactly what it was before.
- OpenAI-compatible and Azure endpoints may cache a repeated start of a prompt on their own;
  nothing is sent differently, and what they report as cached is recorded.
- The run counts the whole prompt either way. Anthropic's cached and cache-written tokens are
  added back into the input count, and both counts are kept in the call record and the trace. The
  run page shows the tokens read from the cache, for example "· 3,100 tokens from cache".

### 8 — The guards

- **The preamble** tells the model that the block is the bank's guidance on how its memos are
  written, not evidence about this borrower; that no figure is to be taken from it; and that the
  documents, the case facts and the instructions win wherever they disagree with it.
- **Facts come from documents.** With a block in the call, extract keeps a fact only when its quote
  is in one of the documents the extractor was shown, and the section's trace counts the facts
  dropped. Without a block nothing changes.
- **Figures are checked against documents only.** The block is never a grounding document. So a
  figure copied from a guide into a draft is flagged as untraceable like any invented figure, and
  the block is never cited and never listed in the Sources appendix.
- **The memo says so.** The data-gap trailer of a memo drafted with the guides names them with
  their versions, says they are screened for borrower names and figures and that an admin reviews
  every change, and says nothing in the memo is evidenced by them. It names only the guides a
  section's trace records were sent with its calls, so a run switched off before any section ran
  gets no such line.
- **The switch.** With `CAM_KNOWLEDGE_BLOCK_ENABLED=false`, a new run freezes no block, and the
  worker sends none, even for a run that froze one earlier. The chat follows the output service's
  own setting. It also stops the analysts' edits (§5b): finalise offers nothing, the notice is
  skipped as `off`, and the admin action is refused as `knowledge_off`. Uploads and guide edits
  are not touched by it. Like every setting in the environment, it takes effect when the service
  starts.

### 9 — What the screen cannot do

The screen finds what has a shape it knows. The rest is left to the admin's review, which D-13
requires anyway, and the review screen says so. A name that stays once in a guide is acceptable
(D-17), so a rare or one-off form that gets through is listed here rather than met with a new
rule. The screen does not catch:

- a name with no legal suffix and no honorific that is on no list and was not learnt, such as a
  person's name alone or "(Fabrikam)";
- a one-word name the platform knows, written in lower case or in mixed capitals, and a learnt
  name in lower case ("contoso");
- a known name of fewer than four characters, and a listed one unless it is two or three capital
  letters;
- a name split by a blank line or by a heading line, or hyphenated across a line break; and the
  first part of a name that wraps right after a full stop on a word that is no suffix word or
  listed abbreviation: "Northwind Petro." then "Chemicals Ltd" keeps "Northwind Petro.";
- a name in straight single quotes, whose opening quote reads as an apostrophe: "'Contoso Steels
  Limited'" keeps "Contoso", and "'Contoso Holdings LLC'" stays whole;
- a company whose name has no distinctive word before an everyday suffix word, a place and words
  of the vocabulary included ("National Trading Est.", "Sohar Example Company", "Yanbu Cement
  Co.", "Nile Sample Trading Company"): the place probe keeps 120 of 120 names of a place and two
  everyday words and 30 of 30 of a place and one, and the held-out battery's company-095 and
  company-096 stay (V4-14, and FIX4 item 1, which keeps public bodies such as "the Mumbai Port
  Trust"); one that is only role words, or places and a legal form ("Holding Company", "a UAE
  LLC", "Sohar LLC"); and one that is a place, a descriptor and a legal form ("Gulf Trading LLC",
  "Gulf Trading Company"). It reads them as kinds of company, so that such phrases in ordinary
  guidance stay;
- a later mention, without its suffix, of a company whose name is only everyday, business or place
  words: "National Example LLC" and "Gulf Steel LLC" go, but nothing is learnt from them, so a
  later "National Example" or "Gulf Steel" stays (V4-15, short-041 to short-044 of the held-out
  battery; and since round 4, short-039, short-040 and short-045, by FIX4 item 1);
- an Indonesian company with a place straight after `PT`: "PT Indonesia Contoso" stays whole;
- a public body or a state company named only by an acronym in the vocabulary, which stays as
  sector context (D-17);
- a suffix word in lower case ("the Contoso group", "Contoso Example limited"), and "JV" or
  "Consortium" after a name ("Contoso-Fabrikam JV", "Northwind Tailspin Consortium"): both are the
  owner's decisions (Residuals);
- a defined short name that is a period, a finance acronym or an everyday word, mentioned again
  in another section: it is learnt for its own section only;
- a name of one word after an ambiguous honorific: "Mirza Contoso", "Colonel Fabrikam", "Cdr.
  Northwind" and "Late Contoso" stay, since an ambiguous honorific needs two name words (V3-19 a);
- the first name before "S/o", "D/o" or "W/o": "Contoso Fabrikam S/o Northwind Fabrikam" becomes
  "Contoso [name removed] [name removed]" (V3-19 b);
- a surname that is a word of the vocabulary, mentioned again alone: "Mr Test Person signs. Person
  also guarantees." keeps the second "Person", because such a surname goes where it stands but is
  never learnt (FIX3 principle 4);
- a person's last name that is a title, business or place word after an ambiguous honorific, or
  when a title or another capitalised word follows it: "Mr Test Price Chief Executive" becomes
  "[name removed] Price Chief Executive";
- an identifier that only its cue marks, when other words stand between them: "the passport
  number of the director, K1234567" stays. After an identifier's cue only the first value goes.
  LLPIN, TAN,
  EPIC, passport, IFSC, SWIFT, EIN, Trade Licence, CR and company numbers go only after their cue;
  an LEI or an ISIN with no cue only when its check digits hold, and an LEI that starts with four
  letters or more only after its cue. In "NINO AB 12 34 56 C" the name rule takes "NINO AB",
  since "AB" is a legal suffix, and the digits stay;
- a local phone number with no leading 0 and no country code ("6123 4567", "138 1234 5678"),
  which goes only after a phone cue; and, after a phone cue, a run grouped in threes ("212 345
  678"), so "Phone 12 345 678 12 345 678" now stays whole (e728598 removed 13 of its digits);
- a date;
- a figure in words with no currency, or an amount with no currency code, sign or word beside it
  ("A 45cr limit"), such as the numbers in a table's later rows under a header row that names the
  currency (the owner's decision, Residuals);
- a plain whole number after a short code ("RO 25", "QR 500"), or a number neither grouped nor
  scaled after `PHP` or `IRR`, which it keeps so that "2 RO plants" and "IRR 15" (a rate of
  return) stay;
- a borrower's own ratio or rate written like a benchmark ("1.25x", "USD 5%"), which it keeps on
  purpose.

The held-out battery of round 3 and its probes (below) found these forms too. By D-17 and FIX4
each is a residual, with no new removal rule or word list. The numbers are held-out cases unless
a probe is named:

- a legal form written before the name, in CIS and Vietnamese usage ("PJSC Contoso", "OOO
  «Relecloud»", "Công ty TNHH Relecloud Việt Nam"): 7 cases (V4-6);
- a bracketed qualifier between an honorific and the name ("Col. (Retd.) Sample Person", "Dr.
  (Mrs.) Sample Person"): 5 cases (V4-7);
- "Md.", "Mohd." and "Ch." before a name: 3 cases (V4-8);
- markdown emphasis with underscores, which every rule reads as part of a word ("_Fabrikam
  Spedition GmbH_", "_AED 5 million_"): 1 case, and 8 of 8 probe forms (V4-9);
- a UPI handle right before a full stop ("Dealers pay to testperson@upi."): 1 case (V4-10);
- the currency forms JD, LL, N, Kshs, R, GHS, USh, TSh and Br ("JD 4.2 million"): 6 cases
  (V4-11);
- a multi-word identifier cue in sentence case ("Sort code", "Trade licence", "ID card"): 1 case,
  and 48 of 66 such cues keep their value in the probe (V4-12);
- a cue that needs "No." written without it ("CR 123456-1", "VAT GB 123 4567 89", "Tax card
  123-456-789"), "RC" before a number, and an account number of 7 digits: 8 cases (V4-13);
- a short name defined after a comma with no cue (", or WGB,", ", PFL,") or with "defined as": 4
  cases (V4-16);
- a firm's join followed by a capitalised descriptor, which reads as a heading ("Northwind & Co.
  Chartered Accountants", "Lamna & Associates Advocates"): 2 cases (firm-029, firm-055) and 16 of
  16 probe forms; with a comma, at the end of a sentence or before a verb the firm goes (V4-5,
  FIX4 item 7);
- the capitals spelling of a mixed-case form that is an acronym of the vocabulary, after a name
  ("| CONTOSO BHD | 51% |", "Contoso SPA supplies ...", "Contoso APS buys ...", "| CONTOSO INVIT
  |"): 8 of 8 probe forms each (0 at e728598), and nothing is learnt from them (V5-3, MEDIUM, the
  cost of FIX4 item 2);
- regional and post-name honorifics not in the lists (Ustaz, Maulana, Cheikh, Otunba, Dott.,
  Ing., Pasha, "-san", one word before Bey): 19 cases (V4-18);
- the Spanish and Portuguese joiners "y" and "e", which leave part of a name ("Coho Indústria e
  [name removed]"): 4 cases (V4-19);
- legal-form spellings not in the list: glued "PteLtd", "SdnBhd" and "PvtLtd", "S/A", "CC",
  "OHG", "PartG mbB", "Gomei Kaisha", and "Enterprise" or "Chartered Accountants" as the only
  ending: 9 cases (V4-20);
- bare names in other shapes: the kunyas "Abu Placeholder" and "Umm Mithal", "ibn" with no
  honorific, a Russian patronymic and a sole proprietorship's name: 5 cases (V4-21);
- an Egyptian "X for Y S.A.E." name in a capitals table row, which "FOR" cuts ("| ADATUM FOR
  INDUSTRIES S.A.E. |"): 1 case (V4-22);
- identifiers of markets outside FIX3's list: EU VAT numbers, codice fiscale, CNPJ and CPF, RFC,
  ABN and ACN, a UK "SC123456", the Russian "Tel 8 (916) 765-43-21" and an M-Pesa till: 13 cases
  (V4-23);
- the amount forms "320 tỷ đồng", "120 oku yen" and "1,200 mdp": 3 cases (V4-24);
- fragments beside a placeholder, which screening again leaves as they are: "[name
  removed].Ltd", "GH[figure removed]", "[name removed] Lestari" (V4-26);
- two international numbers with "00" and only a space between them: "Tel 00971 4 123 4567 00971 4
  765 4321" leaves "765 4321", as at 3f7f266;
- a second local number after "/" or "," with no cue and no trunk 0 ("Tel: 022-2345 6789 / 2345
  6790"), and a pair of 8-digit trunk numbers ("Tel: 01 123456 01 654321" leaves "654321");
- a rare run joined by hyphens: "Tel: 0779 285 8591-077-5636215" leaves "-077-5636215", where
  e728598 left "5636215" (V5-6); a fuzz of 5,000 phone runs leaves 4 digits or more in 1,536
  outputs (1,806 at e728598).

It also removes more than a name, by design:

- the words after an unambiguous honorific, even when they name a place that is no listed place
  of several words: "Sheikh Placeholder Road" becomes "[name removed] Road", and "Sheikh
  Placeholder Medical City" "[name removed] Medical City"; a listed one stays;
- the words before a suffix that starts the next line of a paragraph (H1, Residuals): a title
  line written without "#" that ends in capitalised words, followed by a line that opens with a
  kind of company, reads as one name ("Pharma & Healthcare" then "UK plc borrowers ...");
- a heading or table cell that ends in a firm's join with no capitalised word after it: "## OEMs &
  Partners", "| OEMs & Partners | 40% |" and "## Telcos & Tower Companies" lose the words up to
  the join, and "## Telcos & Co-location Demand" keeps only "-location Demand", as at e728598;
  "## OEMs & Partners Programme" stays.

It removes three more forms, none of them by design (LOW). A place that is also a given name,
now a general word, with a legal form after it: "A Taif LLC", "A Zarqa LLC" and "A Sabah Sdn
Bhd" become "A [name removed]" (V5-5, a side effect of FIX4 item 6). As at e728598, a kind
acronym joined by a hyphen ("An NBFC-MFI Ltd") and a run of counts ("1180 1150 1200 million").
These are 5 of the fifth verification's 235 ordinary lines (42 changed at e728598); none of the
433 held-out ordinary lines changes.

**An amount with its currency code in brackets (SEAM-2, an open point for the owner).** The
screen keeps "4,210 crore (INR)", "4,210 (INR crore)", "4,210 crore (Rs)" and "42 million
(USD)" whole, while it removes "4,210 crore INR", "INR 4,210 crore", "Rs 4,210 crore" and "USD
42 million". The held-out cases and the residuals above name only amounts with no currency code,
sign or word beside them. On the edits path (§5b) each change carries 12 unchanged words of the
draft on each side, so such figures next to an edit reach the edit-notes call, and a model that
copies them leaves them in the proposal; the admin's review before accept is the backstop (D-13,
D-17). `screen.py` is not changed. The options:

1. Record the form here and leave it to the admin's review.
2. Add one narrow rule for a currency code in brackets right after an amount, held to the
   over-removal bounds.

Separately from the screen, the figures in the 12 context words could be masked before the
edit-notes call: the context words only place a change, and a change of figures alone already
counts as no change. ADR-0049's open points give a recommendation.

### 10 — The screens

- "Knowledge base" in the navigation, for every holder of `knowledge:read`, at `/admin/knowledge`.
  The **Guides** tab lists the guides with their version, last update and size, and shows each
  guide, its history and the difference between two versions; a business admin edits and rolls
  back there. The **Uploads** tab, for `knowledge:manage` only, holds the upload form, "Add a
  finalised memo", "Add analysts' edits to a memo" (§5b), the list of uploads (read again every 3
  seconds while one is being read) and the review. A failed upload's sentence says what to do
  next for what it was, a file, a memo or a memo's edits, and offers "Use Merge again" only when
  its notes were kept; a stop while merging, with
  the notes kept, says "Merging stopped before it finished: the service restarted or met an error
  it did not expect. Use Merge again." A virus check that could not be reached reads as that
  ("The virus check could not be reached, so the file was not read. Upload it again later."),
  not as a refusal: the upload's chip reads "not scanned", in amber, in the list and on the
  review. A discard that meets a change of status says "This upload changed while it was being
  discarded. Reload it and try again."; one already decided says "This upload was already
  accepted." or "This upload was already discarded." A model call refused as too long (genai's
  `413 prompt_too_long`, recorded as `model_error` with the error code `prompt_too_long`) is not
  called an outage (SEAM-6): for a file or a memo the sentence says the text sent to the model
  was too long for it, that an admin can send it in smaller pieces by lowering the deployment
  setting `CAM_KNOWLEDGE_CHUNK_CHARS` (no Settings field holds it), and to add it again; for
  edits, that they were too long for this model; at the merge stage, with the notes kept, that
  nothing was changed. The review keeps its "Merge again" button there, which can work once an
  admin shortens the guide.
- The run page's record has a "Knowledge base" row: the guides with their versions and the
  block's size; "No section has been drafted with the guides" while no section was sent the
  block; "No guide was written for this memo's sectors"; "Could not be read when the run
  started"; "Switched off"; or "—" for a run from before.
- The audit page files the eight upload and guide events under "Knowledge-base upload" and
  "Knowledge-base guide", and the ninth, `settings.knowledge_edits_skipped`, under the memo, each
  with a headline in words: "No suggestion from memo {id}" says why for each reason, and an
  edits upload that taught nothing reads "KB-0012: nothing to add". The finalise dialog says,
  only when the edits will be offered, that finalising sends the changes made to the model's
  first draft to the knowledge base, where an admin reviews them. A failed memo's headline says
  "while reading the memo". A
  discarded upload's says what it had been; after the virus check, "it had not been read: the
  virus check could not be reached" (`av_unavailable`), "it had been refused by the virus check"
  (a malware code), or "it had been held by the virus check" for an older event, which carries no
  code.

### Where the build departs from its spec

The four builders recorded these in their hand-offs. None changes a decision.

- **Document service (build:knowledge).**
  - The startup check is registered with `app.on_event("startup")`, as the service's own is: this
    version of FastAPI has no `app.add_event_handler`. It still runs after the service's own
    startup, as the spec wants.
  - One more column, `knowledge_uploads.template_sections`, keeps the template's sections as the
    notes step read them. Merge again uses the same names and purposes, and accept checks for an
    unknown section against them and the previous version, without reading the master.
  - Two more 503 codes: `memo_unavailable`, for a memo that cannot be read for any reason but a
    404, and `template_unavailable`, for an edit or rollback that cannot read the template, or
    finds it empty or over 100 sections.
  - Every note an admin types is at most 2,000 characters.
  - The notes call is told the general guide covers "All sectors".
  - An error the job does not expect fails the upload as `interrupted`. Its log line names only
    the error's type.
  - A guide's row is made at version 0 when the first upload for it is stored (processing,
    quarantined or with no text), so the upload and its events can name it. A refused upload
    makes none, and a hand edit makes the row on its first write.
  - A guide with no version yet reads as version 0 with the template's sections, not 404.
  - `unknown_section` names the codes it refused: `{codes: [...]}`.
  - An accept that changes nothing records `unchanged: true` in its answer and its event; there is
    no column for it.
- **genai (build:genai).**
  - A blank merge reply is unusable (`parse_ok: false`): the notes are never blank, so a blank
    answer would wipe the section. So is a notes reply with no `sections` object.
  - The offline merge returns the current text unchanged when nothing is new, and skips blank and
    repeated note lines, so merging the same notes twice changes nothing.
  - An empty purpose or sector label leaves no trailing space in the user text.
  - On Anthropic the second system block is left out when it is blank, not only when it is empty,
    since the API refuses a blank text block.
  - A cache count that is negative, not a number or a boolean counts as 0.
  - The bounds: a section code is never empty; the notes text is 1 to 30,000 characters; a call
    names 1 to 100 sections; the merge notes are never empty.
  - When the fact guard drops facts, extract logs one line that carries only the count.
- **Orchestration and output (build:orch-output).**
  - Duplicate sectors are dropped, keeping the first. A party with no kind counts as a borrower. A
    missing sector code, or one that is not text, leaves its industry unmapped.
  - A switched-off run still records its sectors and unmapped industries, worked out locally.
  - The block is asked for even with no sector, since the general guide always comes.
  - `unreadable` covers a body of the wrong shape, text with no guide behind it, a body that is
    not JSON and any other unexpected error, so the read always fails open. Blank text is `empty`
    without a hash check.
  - The worker's half of the fact guard, `facts_dropped` on the trace, is built in the worker.
  - An unread block is logged at warning level with its reason code and status only.
- **The SPA (build:spa).**
  - A 404 on a guide is shown as an empty guide ready to write only when the guides list says the
    guide is at version 0.
  - "Merge again" also shows on a failed upload whose notes were kept.
  - The run page row's hover text is the reason code when the block could not be read.
  - `memo_unavailable` and `template_unavailable` have no sentence of their own; the screen shows
    the service's plain message.

### Corrected after review

A backend review and an end-to-end review found seventeen problems (`KB-B1` to `KB-B10`; `H1`,
`M1`, `M2`, `L1` to `L4`). Sixteen are fixed, each with a test seen failing first; `KB-B10` is
not (Residuals).

- **KB-B1 (HIGH): names with an initial, a comma or "&".** "Mr. Test A. Person", "Fabrikam &
  Example LLC" and "Northwind Logistics, Inc." now go whole. A comma counts only before a suffix
  that is no everyday word or short abbreviation, so "the Borrower, Group and Sponsor" stays.
- **H1 (HIGH): a name across a line break.** Between two words of a name there may be one line
  break, so a name the text wraps is still one name. A blank line or a new bullet ends it.
- **KB-B2 (MEDIUM): amounts grouped another way.** "INR 5,00,000", "EUR 1.234.567,89" and
  "CHF 1 234 567" are figures. Grouping by a full stop or a space takes at most six groups, so a
  long run of spaced numbers still screens in a fraction of a second.
- **KB-B3 (MEDIUM): quoted facts were dropped.** Each piece of a quote now loses the quotation
  marks around it and the `.,;:` at its end before it is looked for. A paraphrase is still dropped.
- **KB-B4 and M1 (MEDIUM): "were removed" counted old placeholders.** A count now says what the
  screen removed at that write: from this upload's notes and merge on the review, from the edit on
  an accept or a hand edit, and nothing on an accept with no edit or a rollback. "Your edit was
  checked again before it was saved." shows only when an edit had something removed.
- **KB-B5 and M2 (MEDIUM): a sector code a guide cannot be named by.** Such a code (outside
  `^[a-z0-9_]{1,64}$`) made the block route refuse the whole request, so the memo lost the general
  guide too. Orchestration now lists that industry as unmapped and asks for the rest, and the
  industry master refuses such a code when it is saved (D-7).
- **KB-B6 (MEDIUM): the product field was not screened.** It is now screened before it is stored,
  listed or sent, and kept to its 64 characters.
- **KB-B7 (LOW): the same file twice at once.** The duplicate check runs again in the transaction
  that writes the row, and a partial unique index on the live uploads' sha256 holds it. Merge again
  is refused while the same file is live again.
- **KB-B8 (LOW): switching off did not stop a frozen block.** The worker now checks the switch at
  each call, so no later call of any run sends a block once it is off, queued jobs included.
- **KB-B9 (LOW, in part): every run's block was read by the run lists.** `GET /api/runs` and
  `GET /api/analytics/runs` no longer load the resolution.
- **L1 (LOW).** A guide that got its first version after the proposal says so, instead of "no
  version".
- **L2 (LOW).** The received, ready and accepted events carry `guide_name`, and the audit headline
  names the guide, or "the general guide".
- **L3 (LOW).** The knowledge step calls no model, so `agent_calls` and the run page's agent count
  leave it out.
- **L4 (LOW).** "No version yet" is set in the plain font, not the code font.

### Verified after the fix round

A verifier ran 157 invented names and amounts, in forms the fix round had not listed, through the
screen and through the whole notes pipeline. 100 still got through, into the notes, the proposal,
the accepted version and the block. The screen was extended, with a test for each form (at
391b0fb). The second verification, below, found that several of these rules also removed
ordinary text, and they were changed again; §3 describes the screen as it is now.

- **Names.** Indian and Gulf honorifics (`Shri`, `Smt.`, `Sri` but not "Sri Lanka", `Sayyid`,
  `H.H.`), `Prof.`, `Capt.`, `Engr.`; an honorific in capitals with the name in capitals; no space
  after the full stop ("Mr.Test"); initials run into a surname ("A.K.Person"); `ibn`, `bin al`,
  `de la`, `van der`, `d'` and a joined `al-`; up to six words after an honorific, and a title
  after the name ("Chief Executive") left out of it; firms named by `M/s` or `Messrs`. (`Prof.`,
  `Capt.`, `Sri` and `MR`, `MS`, `DR` in capitals are now ambiguous honorifics, §3.)
- **Companies.** Every suffix in capitals, abbreviations as "Plc", "Llc" and "plc"; Indian forms
  (`Pvt. Ltd.`, `(Pvt) Ltd`, `(P) Ltd`, `Private Limited`, `OPC`); Gulf and other dotted forms
  (`W.L.L`, `L.L.C`, `B.S.C. (c)`, `Q.P.S.C.`, `K.S.C.P.`, `S.A.O.G.`, `S.A.L.`, `Est.`,
  `LLC-FZ`, `SARL`, `S.p.A.`, `Sdn. Bhd.`, `Pte. Ltd.`); `Sons` and `Brothers`; numbers, "+",
  "of", "for" and a place in brackets inside a name; capitals beyond Latin-1 ("Łukawind").
  (`Est.`, `Sons`, `Brothers`, `Group` and the other everyday suffix words now need a distinctive
  word, §3.)
- **Repeats.** A short name defined in brackets goes with the name, and the screen learns each
  name it removes, so "Northwind Logistics LLC ... Northwind" and "Mr Test Person ... Person" both
  go. Across fields this held only for names found in a field's first pass (fixed in the second
  verification).
- **Figures.** 33 more currency codes (`SR`, `KD`, `BD`, `QR`, `RO`, `EGP`, `PKR`, `SGD` and
  others) and the `₨` sign; a code against the number ("AED5m", "5mAED", "Rs.50,000"); negative
  and bracketed amounts; both ends of a range; Swiss grouping; "lakh", "lac", "Mio", "mln";
  currency words; amounts in words with a currency; table headers.
- **Kept.** A phrase made only of role words stays ("the Promoter Group", "a Holding Company",
  "Listed Company peers"), where the fix round's screen removed it. A test holds 46 lines of
  ordinary credit guidance unchanged.
- **Speed.** The log redactor's email pattern took over 20 seconds on a 200 KB run of "A.B." with
  no "@", because it was tried from every character. It is now anchored at the start of a run, in
  the redactor itself, so logs gain too. A second quadratic step, shifting earlier removals after
  a pass, now uses prefix sums. The four 200 KB shapes then tested screened in under a second; the
  second verification found shapes that did not.

After the change, 4 of the 157 get through, all of them in §9: a name split by a blank line, a
word hyphenated across a line break, and two bare names.

### Second verification

A second verification (at dcce4cb) ran a new battery of 226 name and amount forms, 248 lines of
ordinary sector guidance, refuting probes, and the docs against the code. It found leaks the first
battery had not tried, ordinary text the new rules removed, learning that spread those false
names across a guide, and slow shapes. The owner ruled on every finding (`FIX2`), three fixers
worked in parallel (the name rules; the figure and identifier rules; the service, worker and
screens), and an integrator merged them at 2d8be3e. The screen as it is now is in §3 and §9.
Outside it:

- **Edits and the merge.** A hand edit and an accept with edits screen only the sections that
  changed, together; the merge screens all it wrote together (§3, §4). Before, every save screened
  the whole guide again, and learning spread the screen's own false names into every section.
- **The trailer and the run record** name the guides only once a section was sent them (§6, §8),
  and the trailer no longer says the guides hold no borrower names or figures.
- **Smaller fixes.** A master rollback is held to today's rules, and a system's own export imports
  back (Residuals, M2); a value check ends at the end of the text, so a final line break is
  refused; the worker's claim and reaper paths no longer load each run's block (Residuals, KB-B9);
  the fact guard's quote strip is linear; three API messages and the SPA's failure sentences say
  what happened (§10); and the test run's service tokens outlive one whole run.

| Measure | dcce4cb | 2d8be3e |
|---|---|---|
| New battery: forms that get through | 138 of 226, 128 of them not in §9 | 11 of 226, 4 of them not in §9 |
| Company names with a dotted word ("Inds.", "Engg.") that get through | 12 of 12 | 0 of 12 |
| Guidance lines changed, each alone | 55 of 248 | 1 of 248 (a road named after a sheikh) |
| Guidance lines changed, screened as one guide | 80 of 248 | 1 of 248 |
| Refuter's ordinary lines with Group, Holding or Company changed | 27 of 32 | 0 of 32 |
| A 17-line guide of ordinary text, lines changed as one guide | 17 (8 alone), 9 names learnt | 0 (0 alone), nothing learnt |
| The first battery (157 forms) | 4 get through, all in §9 | the same 4 |
| 1 MB of ordinary guidance | 2.55 s | 0.69 s |
| 200 KB of names sharing a first word | 5.13 s | 0.24 s |
| 200 KB of guidance, 2,000 known names starting with "The" | 7.05 s | 0.14 s |
| The slowest adversarial 200 KB shape | 5.13 s | 0.71 s |

Of the 11 forms that get through, 7 were already in §9. The other 4 are "the Contoso group" in
lower case, "Contoso-Fabrikam JV" and "Northwind Tailspin Consortium" (the owner's decisions), and
"Northwind Power Ltd, NPL for short"; §9 and the Residuals now list them. A fuzz of 20,000 texts
and the constructed learning chains found no wrong offset, and screening screened text changed
nothing. Every gate passed on the merged tree: the whole backend suite in one run (8,094 passed,
2 skipped), the 383 SPA tests and the SPA build, and the seed check.

### Third verification

A third verification (at 2d8be3e) ran a held-out battery that round 2's fixers had never seen:
409 name, identifier and amount forms, 374 lines of ordinary guidance, and probes by category of
form. A second checker held the round-2 changes outside the screen to the code (V3B-1 to
V3B-8). On the held-out forms the screen let 38 of the 365 forms in scope through that §9 did
not list (10.4%), names in 17 of 225 (7.6%), where the in-sample battery had let 4 of 226
through. It changed 4 of the 374 ordinary lines, and one adversarial 200 KB shape ("Sdn Bhd Pte
Ltd" repeated) took 5.8 s.

The owner ruled (D-17). The fixes went by category, each swept for the bank's markets rather
than written case by case (FIX3): the vocabulary of the markets (`market_words.py`), the name
rules, the identifier and figure rules, and the service and the SPA. An integrator merged the
four with no conflict (2b2b12f), fixed six seams between them (4ffbbe7) and steadied two timing
tests (ea7a51d, 4d3e7db). The screen as it is now is in §3 and §9. The numbers below are
in-sample: round 3's fixers worked against the third battery.

| Measure | 2d8be3e | 4d3e7db |
|---|---|---|
| Third battery: forms in scope that get through, not in §9 | 38 of 365 | 2 of 365 |
| ...of them names | 17 of 225 | 2 of 225, both one name word after an ambiguous honorific (§9) |
| ...of them identifiers and figures | 21 of 140 | 0 of 140 |
| Its 374 ordinary lines changed, alone or as one guide | 4 | 0 |
| Probe p08's 76 ordinary phrases (descriptors, places, regulators, market words), kept | 36 | 76 |
| Second battery (226 forms): get through, of them not accepted | 11, 4 | 10, 4 (target 3) |
| First battery (157 forms): get through | 4 | 5 (target 4) |
| The second verification's 248 lines of guidance, changed | 1 | 0 |
| "Sdn Bhd Pte Ltd" repeated, 200 KB and 400 KB | 5.76 s, 11.74 s | 0.23 s, 0.47 s |
| The slowest adversarial 200 KB shape | 5.8 s | 0.89 s |
| 1 MB of ordinary guidance | 0.91 s | 0.71 to 0.77 s |

The probes by category tell the same story. Every suffix form, connector, phone, identifier,
defined short name and place stem they tried goes, except 7 of the 25 honorific forms (one name
word after an ambiguous honorific), the first name before "S/o" in 5 of the 15 connector forms,
and 2 of the 31 amounts, which have no currency ("A 45cr limit"); §9 lists all three. Fuzzing
with 3,000 random texts and with 20,000 more found no wrong offset, and screening screened text
changed nothing.

Two leak targets miss by one case each, both from FIX3 principle 4: a surname that is a word of
the vocabulary goes where it stands but is not learnt, so a later bare mention stays ("| MR. TEST
PERSON | Chairman |", then "Person has run the business" in another section; "Mr Test Person
signs. Person also guarantees."). By D-17 a missed target is reported, and no rule was added. No
over-removal bound, offset, idempotency or speed bound is missed.

Outside the screen (V3B-1 to V3B-8): a guide edit's answer names each section left as it was that
still holds a listed name, and the editor says so (§4; V3B-1, V3B-2). The discard event carries
the code the upload had stopped on, so the audit headline tells a scanner outage from a refusal,
and an unscanned upload's chip reads "not scanned" (V3B-4). A failed memo's headline says "while
reading the memo", and a stop with the notes kept says merging stopped (V3B-5). A master rollback
that today's checks refuse says which checks (V3B-6; Residuals, M2), and the discard race has its
own sentence (V3B-7). By D-17, nothing more is built for V3B-1, V3B-3 is declined, and V3B-8
stays a residual (Residuals: *An edit screens only what it changed*, *KB-B8*).

Every gate passed on the merged tree. The whole backend suite ran once on 4d3e7db: 9,051 passed
and 2 skipped, of 9,053 collected, in 691.81 s. The 392 SPA tests, the SPA build, the seed check
and the end-to-end demo (31 checks) passed on 4ffbbe7, whose code 4d3e7db changes in two test
files only. Two earlier whole-suite runs each failed one timing test of the screen, a different
one each time: a pattern's 400 KB scan took 0.157 s against 0.004 s at 100 KB, and a 200 KB shape
1.07 s, where alone they take 0.006 s and 0.53 to 0.73 s. These were stalls of the long run. The
timing helpers now pause the garbage collector and time a miss twice more, keeping the best, and
the third run passed.

### Held-out battery of round 3

A fourth verification (at 4d3e7db) ran a held-out battery that round 3's fixers had never seen:
680 name, identifier and amount cases from 34 markets, 647 of them in scope (the other 33 are
gaps §9 accepts), and 433 lines of ordinary guidance, with probes by category and refuting
checks of its four HIGH findings. The battery, its runner and its classifier ran unchanged, on
4d3e7db and on 3f7f266, the base of round 3.

| Measure | 3f7f266 | 4d3e7db |
|---|---|---|
| Cases in scope that get through, `screen_text` | 187 of 647 (28.9%) | 97 of 647 (15.0%) |
| ...with `screen_content` | — | 98 of 647 (15.1%) |
| ...each group weighted equally | 25.9% | 14.6% (content 14.8%) |
| Names | 106 of 388 (27.3%) | 65 of 388 (16.8%) |
| Identifiers | 70 of 151 (46.4%) | 23 of 151 (15.2%) |
| Figures | 11 of 108 (10.2%) | 9 of 108 (8.3%) |
| By group: person, firm, short name, identifier, company, layout, amount | 53, 9, 20, 70, 17, 7, 11 | 31 of 107, 10 of 61, 10 of 64, 23 of 151, 9 of 97, 5 of 59, 9 of 108 |
| Round-3 target cases that get through | 20 of 34 | 9 of 34 (content 10) |
| Accepted gaps (§9) that stay | 30 of 33 | 25 of 33 (content 28) |
| Ordinary lines changed: alone, as one guide, with every leak case | 6, 6, 11 of 433 | 2, 2, 2 of 433 |
| Screening the battery again changes text; wrong offsets | — | 0 of 1,113 texts; 0 |
| 1 MB of ordinary guidance (text / content) | 0.695 s / 0.684 s | 0.677 s / 0.679 s |

The one extra case with `screen_content` is "WTI", a finance acronym defined as a short name and
learnt in its own section only (V3-14). Two cases that 3f7f266 removed now got through: "Nile
Sample Trading Company" and "Northwind & Co. Chartered Accountants". The two ordinary lines that
changed had changed at 3f7f266 too: "an SOC Ltd is state-owned" and "APRA's APS 220". Round 2's
held-out rate was 10.4%, on its own battery; this one covers more markets and more forms, so the
two rates do not compare directly. In-sample, the third battery stood at 2 of 365 (0.5%) against
15.0% held out: the rules still fit their examples better than their categories.

The probes found 26 problems (V4-1 to V4-26). Four were HIGH, all made or kept by round 3: two
phone numbers in a row lost only part of the second, and screening again changed the text (3 of
6 realistic runs, 8 of 3,000 fuzz texts; 0 at 3f7f266); a 200 KB "Contoso & Co." chain took
1.38 s against the 1 s bound; the rule for a place, one word and an everyday suffix removed public
bodies ("the Mumbai Port Trust") and taught their place ("Mumbai Port"); and the two ordinary
lines above. Thirteen were MEDIUM and nine LOW. The lead ruled by D-17 (FIX4): seven items fixed,
each with a test seen failing first, and the rest left as residuals in §9, with no new removal
rule or word list.

### Fourth fix round

Two fixers worked from e728598, which holds 4d3e7db's code: one on the name rules and the
vocabulary, one on the phone rules. A fifth verification of their merged work found two HIGH
problems in the first names commit (V5-1, V5-2, below), which a second names commit fixed. An
integrator merged both branches and the analysts' edits (§5b) at 49268cd, with no conflict and
no seam to fix.

- **Item 1, V4-3 (HIGH): public bodies.** The rule that took a place, one more capitalised word
  and a singular everyday suffix is gone. An everyday suffix makes a name only after a
  distinctive word, as everywhere else, and a head made only of a place and words of the
  vocabulary is never learnt. "the Mumbai Port Trust", "The Kerala Financial Corporation" and
  "Delhi Transport Corporation" stay, and "Mumbai Port" stays in other sections. The cost, which
  the ruling accepts: "Sohar Example Company", "Gulf Steel Co." and "Yanbu Cement Co." stay too,
  and "Gulf Steel LLC" goes but teaches nothing (§9).
- **Item 2, V4-4 (HIGH): kinds and capitals.** The acronyms for a kind of company (SPV, JV, WOS,
  PSU, NBFC, SME, MSME, OPC, MNC, GRE, SOC and SOE) join `DESCRIPTORS`, so "an SPV LLC" and "an
  SOC Ltd" are kinds. The capitals spelling of a mixed-case legal form is no suffix when it is an
  acronym of the vocabulary, and "SPA" and "APS" join `ACRONYMS`: "Signed SPA", "## Key SPA
  Terms" and "APRA's APS 220" stay, and "Contoso Sdn Bhd" and "FABRIKAM S.P.A." still go. The two
  held-out ordinary lines no longer change.
- **Item 3, V4-1 (HIGH): two phone numbers in a row.** When the span a rule keeps ends inside the
  pattern's match, the scan reads on from the end of that span, so the groups read past it are
  read again. A national number's head stops before the next number's area code (§3), and after a
  phone cue each number of the run goes. "Phones: 022 2345 6789 022 2345 6790." loses both
  numbers in one screening, and screening again changes nothing. Two IBANs in a row now both go as
  well. A second commit finds the point to read on from while the spans are handed out, so a
  pattern with many matches ("AED 1" repeated) scans as fast as before.
- **Item 4, V4-2 (HIGH): speed.** On a "& Co." chain, `_legal` no longer retries every shorter
  match, no longer opens a window for an everyday suffix on a place word alone, and no longer
  reads a refused match's token positions. The first names commit also let a firm's join ("&
  Co.", "& Sons", "& Partners", "& Associates") after a distinctive word make a name before a
  capitalised word. The fifth verification found that this changed 546 of 2,394 guidance
  headings such as "## Telcos & Partners Towers" (V5-1), and that "& Group" and "& Trust" chains
  still took 1.25 to 1.38 s at 200 KB (V5-2). The second commit dropped that exemption, so "&" or
  "and" before an everyday suffix and then a capitalised word is a heading again, as at e728598,
  and it remembers a match refused as a heading by where it ends (§3). On 6,000 random texts
  dense in joins, suffixes and capitals, the output is the same as without that memory.
- **Item 5, V4-17: AML standard setters.** Wolfsberg, Egmont and the FATF-style regional bodies
  join `INSTITUTIONS`: "The Wolfsberg Group questionnaire" and "The Egmont Group" stay.
- **Item 6, V4-25: places that are given names.** "sabah" leaves `PLACES`, as `market_words.py`
  chose, and the places that are also given names (Qassim, Haifa, Najaf, Zarqa, Taif and the
  others) move to `GENERAL`: "Prof. Haifa Placeholder" and "Eng. Qassim Placeholder" go again,
  and no line of the ordinary corpora the ruling named changes. The side effect is in §9: "A
  Taif LLC" now loses "Taif LLC" (V5-5).
- **Item 7, V4-5 and V4-14.** Neither could be restored without a new rule. "Northwind & Co.
  Chartered Accountants" reads as a heading, and "Nile Sample Trading Company" has no distinctive
  word. Both are residuals (§9).

The real company names in tests and comments were replaced with invented ones. The integrator
measured the merged code against the base of the round, e728598:

| Measure | e728598 | 49268cd |
|---|---|---|
| Held-out cases in scope that get through, `screen_text` | 97 of 647 (15.0%) | 100 of 647 (15.5%) |
| ...with `screen_content` | 98 of 647 (15.1%) | 101 of 647 (15.6%) |
| Names, identifiers, figures (`screen_text`) | 65 of 388, 23 of 151, 9 of 108 | 68 of 388 (17.5%), 23 of 151 (15.2%), 9 of 108 (8.3%) |
| Short names (group) | 10 of 64 | 13 of 64 |
| Round-3 target cases that get through | 9 of 34 (content 10) | 12 of 34 (content 13) |
| Held-out ordinary lines changed, in every mode | 2 of 433 | 0 of 433 |
| The third battery, in-sample, not accepted | 2 of 365 (0.5%) | 2 of 365 (0.5%); its output byte for byte the same |
| p08 phrases kept; s02_plain, s08 and v04 lines changed | 76 of 76; 0 of 248, 2, 6 of 83 | the same, byte for byte, and p09 and p13 too |
| "## <plural> <join> <Topic>" headings changed | 0 of 2,394 | 0 of 2,394 (546 after the first names commit) |
| The fifth verification's 235 ordinary lines changed | 42 | 5 |
| Its market names that get through (22 forms of 8) | 24 of 176 | 96 of 176 |
| Screening again changes text: battery, q08, q10, q12 at 3,000 and 5,000 texts | 0, 1 of 81, 3 of 6, 8 and 10 | 0 everywhere, with 0 wrong offsets |
| 1 MB of ordinary guidance (text / content) | 0.681 s / 0.669 s | 0.653 s / 0.644 s |
| 200 KB "Contoso & Co." chain, as the tests time it (text / 15 sections) | 1.11 s / 1.50 s | 0.50 s / 0.93 s |
| 200 KB "& Group" chain (text / 15 sections) | 1.60 s / 1.76 s | 0.69 s / 0.83 s |
| The slowest of the 30 chains of 200 KB in the tests | — | "& Co. Chartered", 0.45 s / 0.94 s |
| `_legal` alone on the "& Co." chain, 400 KB | 2.029 s | 0.793 s (3f7f266: 0.80 s) |
| The slowest pattern's own 400 KB scan | 0.394 s | 0.389 s |

The held-out rate rose by three cases, short-039, short-040 and short-045: each is a later bare
mention of a company whose head is a place and words of the vocabulary ("Gulf Example Steel"),
which item 1 no longer learns. firm-029 and firm-055 get through as they did at e728598 (V4-5).
The market names rose for the same reasons and for the capitals spellings of item 2 (V5-3). By
D-17 these are reported, not met with a rule. Every hard bound of FIX4 is met: no held-out
ordinary line changes; p08, s02_plain, s08, v04, p09 and p13 give the same output as e728598;
screening again changes nothing anywhere; ordinary text takes 0.65 s per MB; every 200 KB shape
is under 1 s; and no pattern's 400 KB scan is over 0.5 s. The margin on speed is small: as 15
sections, the "& Co." chains take 0.93 to 0.95 s, within about 7% of the bound, so the speed
tests could fail on a heavily loaded machine (Residuals).

Every gate passed at 49268cd. The whole backend suite ran once: 9,363 passed and 2 skipped, of
9,365 collected, in 678.58 s. The named knowledge, genai, audit and log-redactor files passed
2,965 of 2,965, the mock digest test among them; the 411 SPA tests, the SPA build, the seed check
and the end-to-end demo (31 checks) passed too.

## Consequences

- A memo is drafted with the bank's own way of writing each section for its sectors, and its
  trailer says which guides, at which versions, shaped it.
- The guides hold the model's generic notes, screened and read by an admin, and never the file
  they came from.
- What analysts change in the model's drafts now reaches the guides too, as suggestions an admin
  accepts or discards (D-18), so the guides learn from the bank's own corrections without any
  memo text or analyst's name being kept.
- Every model call of a memo carries the block, so its input cost grows with the guides' size.
  The cost is visible rather than capped: the guides page shows each guide's size, the run records
  the block's, and the trace shows what came from the provider's cache.
- An upload is an admin's decision alone (D-12): a mistake is undone by a rollback, which is a
  new version, not by a second approver.

## Residuals

- **KB-B10 (LOW, not fixed): an upload is held in memory.** The request body is read and parsed in
  memory, as the spec chose: the multipart library's own path is version-sensitive, and a
  streaming parser would be a new upload path. The review measured the peak: about 200 MiB for a
  25 MB CSV, 266 MiB for 25 MB of random bytes, and 864 MiB, with 30 seconds of parsing, for 25 MB
  of text dense with line breaks: about 8 to 35 times the file's size. The setting allows up to
  500 MB; a cap well below that fits the cost. That is for the owner to decide.
- **KB-B9, the other half.** `GET /api/analytics/findings` and `GET /api/analytics/prompt-demand`
  still read each run's whole resolution, because they use its `case` and `sections`, so they
  parse every run's block too. The review measured findings at about 340 to 490 ms for 40 runs
  with blocks of up to 1,000,000 characters. `GET /api/runs/{id}` reads its one run's, as it must.
  The retention sweep and the startup backfill (each run with no segment, at every start) load
  whole rows too. The worker's claim path, which runs on every claim, and the reaper's sweep no
  longer load it. Reading only the keys needed takes a JSON path query not checked on PostgreSQL
  here. Storing each block once, by its sha256, would end both this cost and the copy on every
  run, but it changes the run's record, so it is a design call.
- **KB-B8, the trailer.** The trailer and the run record name the guides only once a section's
  trace records that its calls were sent the block, and name only the guides those records name,
  so a run switched off before any section ran claims none. A memo with some sections drafted
  before the switch-off and some after still says it was drafted with the guides, without saying
  which sections were. By D-17 this stays a residual (V3B-8). The wording is the owner's to
  choose: for example "Some sections were drafted with ..." in the trailer, and "used in 1 of 2
  sections" on the run page.
- **L3, the other steps.** The retrieval and structure steps make no model call either, and are
  still counted in `agent_calls` and the run page's agent count, as before this build.
- **KB-B4 and M1, the offsets.** The review's `removals` mixes two kinds of record. A notes
  record's offsets point into the notes, which a merge may have rewritten; a merge record's point
  into the proposal. Nothing marks text by offset today, as the screen only counts by kind. Marks
  in the "after" text would need records under a key of their own.
- **M2, for the owner.** The master's sector-code rule can be dropped if the owner prefers the
  orchestration fix alone. The trailer does not name a sector that was left out; the run record
  keeps the unmapped industries. An industry published before this release under such a code is
  still offered in the Uploads scope list, and refused there as `unknown_scope`, until it is saved
  again under a valid code. A rollback is held to today's rules, so it cannot bring such a code
  back; one refused so says, on the masters page and on the prompts page, "Version N cannot be
  rolled back to: it does not pass today's checks (<up to three of the reasons>). Make the change
  in a new version instead." A bundle entry equal to what is published imports as unchanged, so
  this system's own export round-trips. Still refused, by the owner's decision: an older
  bundle's industry with such a code when the industry is new to the target (a new environment,
  a DR site), and its KPI set with it; and an edit of the name alone of such an industry, until
  its code is fixed.
- **H1, the trade-off.** Two capitalised words split across lines can read as one name, and if
  the second line starts with a legal suffix, the words before it go too (before "Group" or
  "Company", only when one of them is distinctive). A heading line, and a full stop that ends a
  sentence or a line, end a name (§3): across them the screen may keep the first part of a name
  (§9), and elsewhere it removes more than the name, never less. A title line written without
  "#" still joins the line after it ("Pharma & Healthcare" then "UK plc borrowers ...").
- **A learnt word goes everywhere in that guide.** A company's first distinctive word, a person's
  surname or a short name, once learnt, is removed wherever it stands with a capital in the same
  guide; in lower case it stays. A short name that is a period, a finance acronym or an everyday
  word is learnt for its own section only. A surname that is a word of the vocabulary is never
  learnt ("Mr Example Green" teaches "Example Green", so "Green Bonds" stays), and neither is a
  company's everyday, business, sector or place word ("Gold" from "Gold Example LLC", "Sohar"
  from "Sohar Fabrikam LLC"), a period or a finance acronym. Names are learnt per screening, so a
  later upload does not inherit them.
- **An edit screens only what it changed.** A hand edit and an accept with edits screen the
  sections whose text changed, so a name the admin lists on that edit is not removed from a
  section the edit left as it was. The answer names each such section (`listed_names_left_in`),
  and the editor tells the admin to edit it (§4). By D-17 that stands, and two options are not
  built: also removing the listed names, exactly and with no learning, from the untouched
  sections (V3B-1, against FIX2's ruling that unchanged sections are stored as they are); and
  carrying into untouched sections a name the edit's own text proves, or one today's screen
  would catch in older stored text (V3B-3). No path screens stored guide text again, so a fix to
  the screen reaches a guide only when that section is edited.
- **Principle 4, as read.** The whole vocabulary is the measure where the evidence for a person's
  name is weak (a capitals line, an honorific that is itself an everyday word) and for learning a
  surname. After any other honorific the person vocabulary is, as in round 2: applied there too,
  principle 4 kept invented names such as "Er. Test Person" and "Late Prof. Test Person", which
  both batteries expect removed, and the over-removal corpora read the same either way. The owner
  may confirm this reading.
- **No market list of name abbreviations.** The abbreviations that names carry
  (`NAME_ABBREVIATIONS`) are in `common_words.py` only, and `market_words.py` has no list that
  joins them, so a market's own abbreviation with a full stop at the end of a line ends the name
  there (§9).
- **The owner's decisions on the second verification, not built:**
  - a suffix word in lower case is no suffix, so "the Contoso group" keeps its name (taking "group"
    after a distinctive word, or leaving it to the review, is open);
  - "JV" and "Consortium" are no suffixes ("Contoso-Fabrikam JV" stays);
  - a table whose header row names the currency ("| Particulars (Rs. in Crore) | FY24 | FY25 |")
    does not make the numbers in its later rows figures: a number with no currency beside it
    stays (§9);
  - an older bundle's industry under a refused sector code, in an empty taxonomy (M2 above).
- **Two addresses joined in a log line.** The log redactor's email pattern is anchored at the start
  of a run of address characters, so of "a@b.com.x@c.com" it redacts the first address only. The
  screen takes the second on its next pass.
- **The locked Anthropic SDK** (0.120.2) is not installed here. The two-block system prompt was
  checked through the installed SDK's own transport only.
- **The end-to-end script cannot see the block fail.** Its trailer checks are substring checks and
  it never reads a run's knowledge status, so it passes whether the block was read or not.
- **The analysts' edits (§5b).** What is left open, beside the owner's three points in §5b:
  - an offer is lost when the output service stops between the commit and the notice; the admin
    action covers it;
  - a notice that times out after the document service made the upload is recorded as
    `knowledge_unavailable`, though a suggestion was made;
  - the first draft is the earliest version the model wrote, so when the model wrote a section
    again and an analyst then edited it, the regeneration's own changes are sent with the
    analyst's; a regeneration followed by a one-word fix, or a restore of a regenerated version,
    sends the whole regeneration;
  - an analyst's edit that a later regeneration replaced teaches nothing, since the signed text
    is the model's;
  - fixed-format sections are not read;
  - the edits are not kept, so the admin cannot read them, only the proposal made from them;
  - the model reads names in the edits, as it reads them in a memo; the screen's limits of §9
    apply to what it writes.
- **The speed margin.** Every 200 KB shape screens in under the 1 s bound, but the "& Co." chains
  screened as 15 sections take 0.93 to 0.95 s, within about 7% of it. The speed tests time a
  case with the garbage collector paused and keep the best of three, yet could still fail on a
  heavily loaded machine. Most of that time is the learning across sections, which round 4 did
  not touch.
- **Kept at the spec's defaults:**
  - a memo's own text is added by link or id, and a list of finalised memos with no names on it
    is a later step; only a memo's analysts' edits are offered when it is finalised (§5b);
  - a block too short for the provider's minimum is not padded, so it is simply not cached;
  - the cache lifetime is the provider's five-minute default;
  - the block is not screened again at run time against names added since it was written;
  - the knowledge tables have no retention sweep, and every version is kept;
  - a section that outgrows the 8,192-token reply cap fails its merge as `model_reply_unusable`,
    and the admin edits that section by hand;
  - the fact guard applies only when a block is present.
