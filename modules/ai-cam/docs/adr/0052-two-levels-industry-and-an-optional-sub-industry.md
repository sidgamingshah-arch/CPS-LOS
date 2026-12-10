# ADR-0052 — Two levels: an Industry, and an optional Sub-industry under it

**Status:** accepted · **Date:** 2026-11-16
**Decisions:** D-24 (`.rearchitecture/DECISIONS.md`). D-6 to D-9 hold here as everywhere.
**Builds on:** ADR-0008 (industry and product prompt variants), ADR-0048 (the knowledge base's
guides), ADR-0050 (portfolio peers), ADR-0047 (change impact).

## Context

The industry master has always held two levels. Each item is one industry (`industry_code`,
`industry_name`) under one sector (`sector_code`, `sector_name`): 73 industries under 17 sectors in
the shipped masters. A case named one industry. Prompt variants and KPI sets were keyed on an
industry only, and the knowledge base kept one guide per sector.

The owner wrote:

> "Keep only two levels Industry and Sub Industry - let go of sector
> Ability to do prompts and KPI at sub industry level as well as the KB
> For now if no sub sector introduced, use sector or industry whichever is level 1"

and, asked how to map the names, chose "Rename the levels".

## Decision

1. **The names change; the stored codes do not.** On every screen and in every model prompt the
   master's sector is the **Industry** (level 1) and its industry is the **Sub-industry**
   (level 2). The payload keeps `sector_code`, `sector_name`, `industry_code` and
   `industry_name`, so no stored master, case, run or guide changes.
2. **A Sub-industry is optional.** The intake screen offers an Industry, then that Industry's
   Sub-industries with "No sub-industry — use the industry" first. A case's `industry_code`
   (and a party's) holds the Sub-industry's code when one was chosen, else the Industry's. The
   document service accepts either.
3. **The two levels never share a code.** A master whose `sector_code` is another item's
   `industry_code`, or whose `industry_code` is a sector code, is refused (422), so one code
   names one level everywhere.
4. **Prompts at both levels.** A prompt variant may be keyed on an Industry or a Sub-industry.
   The ladder is: Sub-industry + product, Sub-industry, Industry + product, Industry, product,
   base. A Sub-industry with no wording of its own is served by its Industry's.
5. **KPI sets at both levels.** `GET /api/masters/resolve/kpi-set/{code}` answers the
   Sub-industry's own set, else its Industry's, and says which in `kpi_set_code`. For an
   Industry code it names the Industry at both levels (`industry_code` and `industry_name` are
   the Industry's) with `level: "industry"`; a Sub-industry's answer has `level: "sub_industry"`.
   `{{industry_name}}` therefore prints whichever level the case was filed at.
6. **Guides at both levels.** The Industry guide is `sector-<code>`, as before. A Sub-industry
   may have its own guide, `sub-<code>` (scope `sub_industry`), filed under its Industry. An
   upload scoped to a Sub-industry goes into that guide. A finalised memo, or its edits, sent
   without a scope still goes into the Industry's guide, as before. A run asks for the Industry
   guides and then the Sub-industries' guides (`GET /api/knowledge/block?sectors=&industries=`);
   a guide not yet written adds nothing. The guides list shows each Industry, with any
   Sub-industry guide that has been written under it.
7. **Everything else reads either code.** Portfolio peers compare within the Sub-industry and
   widen to its Industry; a case filed at the Industry level is compared within its Industry.
   The industry-report lookup, the dashboard's labels and the change-impact report read an
   Industry code too. Retiring an Industry's last Sub-industry takes the Industry with it, so
   the impact report names what is written for the Industry (it does not block).

## Consequences

- Nothing stored needs migrating. A deployment's existing prompts, KPI sets and guides keep
  working at the level they were written for: an industry-keyed variant now serves a
  Sub-industry, and a sector guide is an Industry guide.
- An Industry exists only while one of its Sub-industries is published: the master has no row of
  its own for level 1. An Industry with no Sub-industry needs one master item whose two codes
  differ.
- A Sub-industry's guide is listed only once something is filed under it, so the guides list
  is not 73 empty rows.
