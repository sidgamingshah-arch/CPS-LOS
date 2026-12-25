/**
 * Role → workspace scope + landing view.
 *
 * The sidebar is filtered by `canOpen` (app-context): the AI-capability gate
 * (which hides only a WHOLLY-AI screen — Credit Intel) plus a ROLE gate from
 * this module: an item is shown when BOTH pass. The role gate is evaluated
 * against each screen's LEGACY `scopeGroup` (screens.ts), not its display group.
 *
 * Two invariants govern the design and are the reason nothing is ever hidden
 * from the demo super-user, an ADMIN, or the CRO:
 *
 *  1. **Default-permissive.** The escape hatch (`seesAll`) short-circuits the
 *     whole filter to "show everything" for see-all actors (demo.user),
 *     see-all roles (CRO / BOARD_COMMITTEE / ADMIN), an actor with NO roles,
 *     and an actor whose roles are ALL unmapped. Filtering only ever *narrows*
 *     for a role we positively recognise.
 *  2. **Config-driven, with a baked-in fallback.** The concrete map lives in
 *     the `ROLE_WORKSPACE` master (generic master engine) and is read at login;
 *     when that master is absent/unreachable we fall back to {@link FALLBACK}
 *     below, so the UI works stand-alone. A master record for a role fully
 *     overrides that role's fallback entry.
 *
 * The `Overview` group (Portfolio Dashboard · My Workspace · Copilot) is always
 * in scope for everyone, so no role is ever stranded without a landing page.
 *
 * Nav SCOPE (above) and the My Workspace LANES (`personasFor`, below) are separate: a see-all nav
 * scope never turns into an ADMIN lane. Lanes are the union of the roles an identity holds.
 */

/* ---- LEGACY role-scope group titles ----
   These are the sidebar group titles the nav had BEFORE the lifecycle redesign. The sidebar now
   displays different groups (screens.ts DISPLAY_GROUPS), but every screen keeps its legacy
   `scopeGroup` (screens.ts), and role scope is evaluated against THAT — because the FALLBACK map
   below and the seeded ROLE_WORKSPACE master records are keyed by these exact strings. Renaming
   one here silently narrows or widens every role that names it, so they stay frozen. */
export const GROUP_OVERVIEW = "Overview";
export const GROUP_ORIGINATE = "Originate";
export const GROUP_ASSESS = "Assess & Decide";
export const GROUP_LIMITS = "Limits";
export const GROUP_PORTFOLIO = "Portfolio & Monitoring";
export const GROUP_CONFIG = "Configure & Govern";

export const ALL_GROUPS = [
  GROUP_OVERVIEW, GROUP_ORIGINATE, GROUP_ASSESS, GROUP_LIMITS, GROUP_PORTFOLIO, GROUP_CONFIG,
];

/** The legacy role-scope group titles (frozen; see above). Alias of ALL_GROUPS for clarity. */
export const LEGACY_SCOPE_GROUPS: readonly string[] = ALL_GROUPS;

/** Roles that see the entire platform (default-permissive escape). */
export const SEE_ALL_ROLES = new Set<string>(["CRO", "BOARD_COMMITTEE", "ADMIN", "SUPER"]);

/** Actors that always see everything regardless of role (the demo super-user). */
// ui-contract: allow fabricated-actor — a scope policy constant, never sent as an actor
export const SEE_ALL_ACTORS = new Set<string>(["demo.user"]);

/** The resolved, effective scope for the acting identity. */
export interface Workspace {
  /** True → show the whole platform (demo / admin / CRO / unmapped). */
  seeAll: boolean;
  /** Whole nav-groups granted (group titles). Always includes Overview. */
  groups: string[];
  /** Extra individual nav-keys granted on top of the groups. */
  items: string[];
  /** Landing nav-key on login / actor change (module navigation). */
  landing: string;
  /**
   * Landing nav-key on login in CASE navigation (docs/CASE-NAV-PLAN.md §2.5): the ROLE_WORKSPACE
   * `caseLanding` of the first held role in LANDING_PRIORITY, else `home`. It applies to see-all
   * identities too (they land on My Workspace in case mode).
   */
  caseLanding: string;
}

/** The two navigation modes (§2.1): case-led (the case frame and its stages) or by module (the workbench tab strip). */
export type NavMode = "case" | "modules";
export const NAV_MODES: readonly NavMode[] = ["case", "modules"];
export const isNavMode = (v: unknown): v is NavMode => v === "case" || v === "modules";

/** One role's scope fragment (fallback entry or a ROLE_WORKSPACE master payload). */
export interface RoleScope {
  seeAll?: boolean;
  groups?: string[];
  items?: string[];
  landing?: string;
  /** The role's default navigation mode (ROLE_WORKSPACE only; a bad value is skipped). */
  navMode?: NavMode;
  /** The role's case-mode landing (ROLE_WORKSPACE only; a bad value is skipped). */
  caseLanding?: string;
}

export type RoleWorkspaceMap = Record<string, RoleScope>;

/**
 * Baked-in conservative fallback map keyed by the roles in the ACTOR_ROLE master.
 * Additive: a multi-role actor gets the UNION of every mapped role's groups/items.
 * `home` is the role-scoped landing dashboard (RoleDashboard); `dashboard` is the
 * existing portfolio dashboard (kept as the PORTFOLIO / see-all landing).
 */
export const FALLBACK: RoleWorkspaceMap = {
  // The Asset Quality Dashboard (portfoliodashboard, Theme M) reads only GET /portfolio/api/portfolio/dashboard, which
  // needs ProtectedAction.REPORT_DATASET_BANKWIDE. Its scope group is one no role-scoped entry holds, so it is an ITEM
  // of exactly the entries below whose role holds that action as shipped (RM_HEAD, CREDIT_OPS, CREDIT_OFFICER,
  // CREDIT_COMMITTEE, COMPLIANCE, PORTFOLIO; the CRO sees everything). A role without it (CAD / loan / treasury ops,
  // the LIE, collections) never meets a tab that can only answer 403. The workbench selftest reads the action's roles
  // from ProtectedAction.java and fails when this grant and the server's set drift apart.
  // The Dashboard Designer (dashboarddesigner, U5) runs every widget as the reader under ProtectedAction.REPORT_RUN, so it is an ITEM of exactly the entries whose role holds that action as shipped (RM, RM_HEAD, CREDIT_OPS, CREDIT_OFFICER, CREDIT_COMMITTEE).
  // Proposal Commentary is drafted by the relationship side too, so the RM keeps it as an item (it left the
  // always-in-scope Overview set: a portfolio or compliance identity no longer meets a lone "Proposal Commentary").
  // The Workflow Tracker is an item for both: the deal's owning RM is the only person who may withdraw its workflow
  // (owner decision 2026-12-03), and the RM head reassigns an absent owner, so both must be able to open it.
  // Facility Assessment (Theme B1-B3) is an item for the RM too: a read of the assessed limits against what the RM
  // proposed (the analyst runs it; a credit officer confirms it).
  // Quick decision (H.7): both hold auto-decision-quote, an indicative read of the automated-decision policy.
  // Channel Intake (Theme I): the register is read under channel-intake-review (RM, RM_HEAD, CREDIT_OPS,
  // CREDIT_OFFICER, CREDIT_HEAD, COMPLIANCE) and its one gate is an originating role's, so it is an item of exactly
  // those entries; the analyst (originate, no channel-intake-review) would meet only a 403. A see-all identity (the
  // CRO, an ADMIN, an identity whose roles are all unmapped such as the policy officer) still reaches it by invariant 1
  // above, as it reaches every other action-gated screen (Quick decision, Data protection, Branding, API usage): the
  // register then renders ONE refusal notice naming the review role, never an empty table (review a-r2-13 kept this
  // rather than add a per-screen exception to the see-all escape; channel_intake_ui.mjs §6 asserts the notice).
  RM:               { groups: [GROUP_ORIGINATE], items: ["commentary", "workflowtracker", "assessment", "autodecisionquote", "channelintake", "dashboarddesigner"], landing: "home" },
  RM_HEAD:          { groups: [GROUP_ORIGINATE], items: ["commentary", "workflowtracker", "portfoliodashboard", "autodecisionquote", "channelintake", "dashboarddesigner"], landing: "home" },
  ANALYST:          { groups: [GROUP_ORIGINATE, GROUP_ASSESS], landing: "home" },
  // Disbursement & CPs (owner default, reversible — docs/CASE-NAV-PLAN.md §14 Q2): CREDIT_OPS holds
  // DISBURSEMENT_REQUEST (ProtectedAction.java:18), so the drawdown request screen is in its scope.
  CREDIT_OPS:       { groups: [GROUP_ORIGINATE, GROUP_ASSESS], items: ["disbursement", "portfoliodashboard", "channelintake", "dashboarddesigner"], landing: "home" },
  // The spread's checker: Confirm spread is a maker-checker gate whose maker is the analyst (or the
  // adopter of a FinExtract batch), so the credit officer who confirms it needs the grid itself.
  // Disbursement & CPs (same owner default): CREDIT_OFFICER holds DISBURSEMENT_AUTHORIZE (ProtectedAction.java:21).
  // Deal Pipeline (owner default, reversible — docs/NAV-REDESIGN.md §2.2): the list is how a case worker FINDS a
  // case; it is a read, and originating stays refused to these roles (ProtectedAction.ORIGINATE; + New deal hidden).
  // Automated Decision Monitoring (H.5): the credit officer reviews the QA sample of automated decisions there.
  CREDIT_OFFICER:   { groups: [GROUP_ASSESS], items: ["spreading", "disbursement", "deals", "autodecisionmonitor", "portfoliodashboard", "channelintake", "dashboarddesigner"], landing: "home" },
  CREDIT_COMMITTEE: { groups: [GROUP_ASSESS], items: ["deals", "portfoliodashboard", "dashboarddesigner"], landing: "home" },
  // Compliance is a control function (2nd/3rd line): oversight of governance + audit, NOT origination.
  // The backend also blocks a COMPLIANCE actor from originating (ProtectedAction.ORIGINATE).
  // Counterparties (owner default, reversible — docs/NAV-REDESIGN.md §2.2): screening dispositions and the CDD / KYC
  // sign-off are compliance's own acts (creator ≠ signer is enforced server-side), so the screen they live on is in scope.
  COMPLIANCE:       { groups: [GROUP_PORTFOLIO], items: ["governance", "audit", "notifications", "counterparties", "dataprotection", "accessreport", "useradmin", "portfoliodashboard", "channelintake"], landing: "home" },
  // G3: the data-protection officer runs the purposes / consents / retention / data-subject register, and reads the trail.
  DATA_PROTECTION_OFFICER: { groups: [], items: ["dataprotection", "audit", "counterparties"], landing: "home" },
  // Ops roles own limit setup / disbursement / drawing power → the Limits section; monitoring roles
  // own the Portfolio & Monitoring section. Roles that do both get both (the split is structural).
  PORTFOLIO:        { groups: [GROUP_LIMITS, GROUP_PORTFOLIO], items: ["portfoliodashboard"], landing: "dashboard" },
  CAD_OPS:          { groups: [GROUP_ASSESS, GROUP_LIMITS, GROUP_PORTFOLIO], items: ["deals"], landing: "home" },
  LOAN_OPS:         { groups: [GROUP_LIMITS, GROUP_PORTFOLIO], landing: "home" },
  TREASURY_OPS:     { groups: [GROUP_LIMITS, GROUP_PORTFOLIO], landing: "home" },
  LIE:              { groups: [GROUP_PORTFOLIO], landing: "home" },
  COLLECTIONS_OPS:  { groups: [GROUP_PORTFOLIO], landing: "home" },
  COLLECTIONS_HEAD: { groups: [GROUP_PORTFOLIO, GROUP_ASSESS], landing: "home" },
  LEGAL:            { groups: [GROUP_ASSESS], items: ["deals"], landing: "home" },
  // See-all roles — explicit for clarity; seesAll() also short-circuits on them.
  CRO:              { seeAll: true, landing: "dashboard" },
  BOARD_COMMITTEE:  { seeAll: true, landing: "dashboard" },
  ADMIN:            { seeAll: true, landing: "dashboard" },
};

/** Landing precedence when an actor holds several mapped roles (first match wins). */
const LANDING_PRIORITY = [
  "CRO", "BOARD_COMMITTEE", "ADMIN",
  "CREDIT_COMMITTEE", "CREDIT_OFFICER", "CREDIT_OPS",
  "RM_HEAD", "RM", "ANALYST",
  "CAD_OPS", "LEGAL", "COMPLIANCE",
  "PORTFOLIO", "COLLECTIONS_HEAD", "COLLECTIONS_OPS", "LOAN_OPS", "TREASURY_OPS", "LIE",
];

/**
 * Parse the ROLE_WORKSPACE master (generic master-engine records: `recordKey`
 * = role, `payload` = { groups?, items?, landing?, seeAll? }) into an override
 * map. Robust to a missing/oddly-shaped payload — a bad record is skipped, not
 * thrown, so a malformed master can never blank the nav.
 */
export function parseRoleWorkspaceMaster(records: any[] | null | undefined): RoleWorkspaceMap {
  const out: RoleWorkspaceMap = {};
  if (!Array.isArray(records)) return out;
  for (const r of records) {
    const role = r?.recordKey;
    const p = r?.payload;
    if (!role || !p || typeof p !== "object") continue;
    const scope: RoleScope = {};
    if (Array.isArray(p.groups)) scope.groups = p.groups.map(String);
    if (Array.isArray(p.items)) scope.items = p.items.map(String);
    if (typeof p.landing === "string") scope.landing = p.landing;
    if (typeof p.seeAll === "boolean") scope.seeAll = p.seeAll;
    // Case navigation (§4): accepted only when valid; a bad value is skipped, never thrown.
    if (isNavMode(p.navMode)) scope.navMode = p.navMode;
    if (typeof p.caseLanding === "string" && /^[\w-]+$/.test(p.caseLanding)) scope.caseLanding = p.caseLanding;
    out[String(role)] = scope;
  }
  return out;
}

/** Effective role map: baked-in fallback with any ROLE_WORKSPACE master overrides layered on top (per role). */
function effectiveMap(overrides?: RoleWorkspaceMap): RoleWorkspaceMap {
  if (!overrides || Object.keys(overrides).length === 0) return FALLBACK;
  return { ...FALLBACK, ...overrides };
}

/**
 * The default-permissive escape. True → the identity sees the whole platform.
 * Fires for the demo super-user, any see-all role, an actor with no roles, and
 * an actor whose roles are ALL unmapped (we never narrow for a role we don't
 * positively recognise).
 */
export function seesAll(actor: string, roles: string[], overrides?: RoleWorkspaceMap): boolean {
  if (SEE_ALL_ACTORS.has(actor)) return true;
  if (!roles || roles.length === 0) return true;              // no roles → permissive
  const map = effectiveMap(overrides);
  if (roles.some((r) => SEE_ALL_ROLES.has(r) || map[r]?.seeAll)) return true;
  const anyRecognised = roles.some((r) => map[r] && !map[r].seeAll);
  if (!anyRecognised) return true;                            // roles present but all unmapped → permissive
  return false;
}

function pickLanding(roles: string[], map: RoleWorkspaceMap, dflt: string): string {
  for (const r of LANDING_PRIORITY) {
    if (roles.includes(r) && map[r]?.landing) return map[r]!.landing!;
  }
  // any mapped role that isn't in the priority list
  for (const r of roles) if (map[r]?.landing) return map[r]!.landing!;
  return dflt;
}

/**
 * See-all landing: the portfolio dashboard, unless a see-all role explicitly
 * overrides it. A super-user's natural home is the whole-book view, never a
 * narrow persona home inherited from an incidental operational role.
 */
function seeAllLanding(list: string[], map: RoleWorkspaceMap): string {
  for (const r of list) if (SEE_ALL_ROLES.has(r) && map[r]?.landing) return map[r]!.landing!;
  return "dashboard";
}

/** The first held role (LANDING_PRIORITY, then any other held role) whose scope states `field`. */
function firstStated<K extends "navMode" | "caseLanding">(roles: string[], map: RoleWorkspaceMap, field: K): RoleScope[K] | undefined {
  for (const r of LANDING_PRIORITY) if (roles.includes(r) && map[r]?.[field] != null) return map[r]![field];
  for (const r of roles) if (map[r]?.[field] != null) return map[r]![field];
  return undefined;
}

/** Resolve the effective workspace (scope + landing) for the acting identity. */
export function resolveWorkspace(actor: string, roles: string[], overrides?: RoleWorkspaceMap): Workspace {
  const map = effectiveMap(overrides);
  const list = roles || [];
  const caseLanding = firstStated(list, map, "caseLanding") ?? "home";
  if (seesAll(actor, list, overrides)) {
    return { seeAll: true, groups: [...ALL_GROUPS], items: [], landing: seeAllLanding(list, map), caseLanding };
  }
  const groups = new Set<string>([GROUP_OVERVIEW]);
  const items = new Set<string>();
  for (const r of list) {
    const w = map[r];
    if (!w) continue;
    (w.groups || []).forEach((g) => groups.add(g));
    (w.items || []).forEach((i) => items.add(i));
  }
  return { seeAll: false, groups: [...groups], items: [...items], landing: pickLanding(list, map, "home"), caseLanding };
}

/** True iff a nav-group is (at least partly) in scope. */
export function isNavGroupInScope(ws: Workspace, groupTitle: string): boolean {
  return ws.seeAll || ws.groups.includes(groupTitle);
}

/** True iff a specific nav item is in the role's scope (group-granted OR item-granted). */
export function isNavItemInScope(ws: Workspace, groupTitle: string, itemKey: string): boolean {
  if (ws.seeAll) return true;
  if (ws.groups.includes(groupTitle)) return true;
  return ws.items.includes(itemKey);
}

/* ---- persona lanes (drive the RoleDashboard layout) ---- */
export type Persona = "RELATIONSHIP" | "CREDIT" | "RISK" | "CAD" | "PORTFOLIO" | "ADMIN";

/** Lane order on My Workspace (stable, so a multi-role identity always reads the same way). */
export const PERSONA_ORDER: readonly Persona[] = ["RELATIONSHIP", "CREDIT", "RISK", "CAD", "PORTFOLIO", "ADMIN"];

/**
 * Each held role's workspace lane (P1-WS-a: lanes come from the roles the identity HOLDS).
 * A role absent from this map contributes no lane; it never falls through to ADMIN.
 *  - The authority roles CREDIT_COMMITTEE / BOARD_COMMITTEE / CRO decide routed deals → CREDIT; the
 *    CRO also owns book oversight → PORTFOLIO. CRO and BOARD_COMMITTEE widen the NAV scope
 *    (SEE_ALL_ROLES in `resolveWorkspace`), but they never grant the ADMIN lane.
 *  - CREDIT_HEAD → CREDIT (KNOWN-DEFECTS refute minor 9): pricing concessions, notings and re-rates
 *    route to CREDIT_HEAD (ApprovalRouter's CREDIT_OFFICER → CREDIT_HEAD → CREDIT_COMMITTEE ladder), and
 *    the CREDIT lane is where those queues render. With no entry, credit.head had no lane at all — and,
 *    holding no deal lane, defaulted to module navigation; it now defaults to case navigation like the
 *    other credit roles (`resolveNavMode`, DEAL_LANES).
 *  - ADMIN comes only from ADMIN or SUPER.
 *  - POLICY_APPROVER / MODEL_RISK (rule-pack sign-off) have no queue lane today; their work opens on
 *    Rule Packs, which their nav scope reaches.
 */
const ROLE_LANES: Record<string, Persona[]> = {
  RM: ["RELATIONSHIP"],
  RM_HEAD: ["RELATIONSHIP"],
  CREDIT_OFFICER: ["CREDIT"],
  CREDIT_HEAD: ["CREDIT"],
  CREDIT_COMMITTEE: ["CREDIT"],
  BOARD_COMMITTEE: ["CREDIT"],
  CRO: ["CREDIT", "PORTFOLIO"],
  CREDIT_OPS: ["CREDIT"],
  LEGAL: ["CREDIT"],
  ANALYST: ["RISK"],
  CAD_OPS: ["CAD"],
  LOAN_OPS: ["CAD"],
  TREASURY_OPS: ["CAD"],
  LIE: ["CAD"],
  PORTFOLIO: ["PORTFOLIO"],
  COLLECTIONS_HEAD: ["PORTFOLIO"],
  COLLECTIONS_OPS: ["PORTFOLIO"],
  // Compliance is oversight, not coverage — bucketed with the portfolio / monitoring lane.
  COMPLIANCE: ["PORTFOLIO"],
  ADMIN: ["ADMIN"],
  SUPER: ["ADMIN"],
};

/**
 * The union of every held role's lane, in {@link PERSONA_ORDER}. Empty when no held role maps to a
 * lane — the page says so rather than inventing one. Precedence (review correction): a SEE_ALL_ACTORS
 * identity (the demo super-user) is NOT special-cased and SEE_ALL_ROLES grant no lane of their own; it
 * renders its held roles' lanes like anyone else and RoleDashboard adds the DEMO SUPER-USER badge.
 * Nav scope (`resolveWorkspace().seeAll`) is separate and unchanged.
 */
export function personasFor(actor: string, roles: string[]): Persona[] {
  void actor; // lanes come from roles only — the actor name never grants a lane
  const held = new Set<Persona>();
  for (const r of roles ?? []) for (const p of ROLE_LANES[String(r).toUpperCase()] ?? []) held.add(p);
  return PERSONA_ORDER.filter((p) => held.has(p));
}

/* ---- navigation mode (case navigator, docs/CASE-NAV-PLAN.md §2.1) ---- */

/** The lanes whose holders work a deal: they default to case navigation. */
export const DEAL_LANES: readonly Persona[] = ["RELATIONSHIP", "CREDIT", "RISK", "CAD"];
/**
 * Roles that work a deal's collections case although their lane is PORTFOLIO (plan correction): they
 * default to case navigation too.
 */
export const CASE_MODE_ROLES: ReadonlySet<string> = new Set(["COLLECTIONS_OPS", "COLLECTIONS_HEAD"]);

export type NavModeResolution = { mode: NavMode; source: "explicit" | "role" | "default" };

/**
 * The effective navigation mode (pure). Precedence:
 *  1. the actor's explicit choice (stored per actor by the shell, `helix.nav.mode`);
 *  2. ROLE_WORKSPACE `navMode` for the first held role in LANDING_PRIORITY (then any held role);
 *  3. the default: `case` when the held roles' lanes include RELATIONSHIP / CREDIT / RISK / CAD, or the
 *     roles include COLLECTIONS_OPS / COLLECTIONS_HEAD; otherwise `modules` (portfolio, compliance,
 *     policy / model-risk sign-off, administration, no roles).
 * See-all is not a reason for either mode: it widens scope, never the default.
 */
export function resolveNavMode(actor: string, roles: string[], overrides?: RoleWorkspaceMap,
                               explicit?: NavMode | null): NavModeResolution {
  if (isNavMode(explicit)) return { mode: explicit, source: "explicit" };
  const list = (roles ?? []).map((r) => String(r).toUpperCase());
  const stated = firstStated(list, effectiveMap(overrides), "navMode");
  if (isNavMode(stated)) return { mode: stated, source: "role" };
  const lanes = personasFor(actor, list);
  const deal = lanes.some((l) => DEAL_LANES.includes(l)) || list.some((r) => CASE_MODE_ROLES.has(r));
  return { mode: deal ? "case" : "modules", source: "default" };
}

/** True for the demo super-user identity (badged DEMO SUPER-USER on My Workspace; owner decision (h)7 is open). */
export function isDemoSuperUser(actor: string): boolean {
  return SEE_ALL_ACTORS.has(actor);
}

/* ---- the sidebar's quick access (docs/NAV-REDESIGN.md §2.1) ---- */

/**
 * The screens each lane reaches for every day, most-used first. The sidebar shows the union for the lanes an
 * identity holds (PERSONA_ORDER), filtered by what it can open (canOpen), up to QUICK_ACCESS_MAX. A shortcut, never
 * a scope: it adds nothing the role scope does not already allow.
 */
const LANE_QUICK: Record<Persona, readonly string[]> = {
  RELATIONSHIP: ["deals", "counterparties", "opportunities"],
  CREDIT: ["deals", "notings"],
  RISK: ["deals"],
  CAD: ["deals", "cad", "limits"],
  PORTFOLIO: ["dashboard", "exposures", "exceptions", "mis"],
  ADMIN: ["masters", "rulepacks", "audit"],
};
/**
 * A role's own daily screens, shown AHEAD of its lane's: rule-pack sign-off and access administration (roles with
 * no lane), and the desks a lane's shortcuts do not name — compliance oversees governance and the trail, the
 * independent engineer files visit reports and watches escrow, loan ops releases drawdowns against drawing power,
 * treasury ops keeps the country / FI limits.
 */
const ROLE_QUICK: Record<string, readonly string[]> = {
  POLICY_APPROVER: ["rulepacks", "memotemplates", "policylibrary"],
  CREDIT_ADMIN: ["memotemplates", "policylibrary"],
  MODEL_RISK: ["rulepacks", "calibrationpreview"],
  ACCESS_ADMIN: ["useradmin", "masters"],
  DATA_PROTECTION_OFFICER: ["dataprotection", "audit"],
  COMPLIANCE: ["counterparties", "audit", "governance"],
  LIE: ["monitoringartifacts", "escrow"],
  LOAN_OPS: ["disbursement", "drawingpower"],
  TREASURY_OPS: ["icrcountry"],
};
export const QUICK_ACCESS_MAX = 5;

/**
 * The quick-access keys for an identity (before the canOpen filter and the cap), in display order: the held roles
 * in landing precedence (the role that decides the landing leads; any other held role after it), each contributing
 * its own desk (ROLE_QUICK) and then its lane's shortcuts. A single-role identity gets its desk first; a multi-role
 * one leads with its most senior role's work rather than with whichever minor desk it also holds.
 */
export function quickAccessKeys(actor: string, roles: string[]): string[] {
  void actor; // like the lanes, shortcuts come from roles only
  const held = (roles ?? []).map((r) => String(r).toUpperCase());
  const ordered = [...LANDING_PRIORITY.filter((r) => held.includes(r)), ...held.filter((r) => !LANDING_PRIORITY.includes(r))];
  const out: string[] = [];
  const push = (k: string) => { if (!out.includes(k)) out.push(k); };
  for (const r of ordered) {
    (ROLE_QUICK[r] ?? []).forEach(push);
    for (const lane of ROLE_LANES[r] ?? []) LANE_QUICK[lane].forEach(push);
  }
  return out;
}

/**
 * The roles that may originate a deal (helix-common ProtectedAction.ORIGINATE: RM, RM_HEAD, ANALYST, CREDIT_OPS).
 * The sidebar's "+ New deal" is shown to their holders only — a hint that mirrors the server, which decides.
 */
export const ORIGINATE_ROLES: ReadonlySet<string> = new Set(["RM", "RM_HEAD", "ANALYST", "CREDIT_OPS"]);
/**
 * helix-common ProtectedAction.CHANNEL_INTAKE_REVIEW's roles (Theme I): the bank's person-only channel-intake reads
 * (register, documents verdict, channel decision readiness / record). The server decides; this only keeps a screen from
 * firing reads that can only answer 403.
 */
const CHANNEL_INTAKE_REVIEW_ROLES = new Set(["RM", "RM_HEAD", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD", "COMPLIANCE"]);
export function mayReviewChannelIntake(roles: string[]): boolean {
  return (roles ?? []).some((r) => CHANNEL_INTAKE_REVIEW_ROLES.has(String(r).toUpperCase()));
}

export function mayOriginate(roles: string[]): boolean {
  return (roles ?? []).some((r) => ORIGINATE_ROLES.has(String(r).toUpperCase()));
}

/** Human-friendly label for a persona lane (dashboard heading). */
export function personaLabel(p: Persona): string {
  switch (p) {
    case "RELATIONSHIP": return "Relationship workspace";
    case "CREDIT": return "Credit workspace";
    case "RISK": return "Risk & analysis workspace";
    case "CAD": return "Administration & operations workspace";
    case "PORTFOLIO": return "Portfolio workspace";
    case "ADMIN": return "Platform administration workspace";
    default: return "Workspace";
  }
}
