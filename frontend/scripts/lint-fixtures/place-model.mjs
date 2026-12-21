// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs): a tiny, self-consistent screens.ts registry with
// its case-stages / workbenches modules, the shape journey-place and workbench-place read from the real tree.
// mutate() returns a deep copy with one defect planted, for the must-fire cases.
export const SCREENS = `
const ALL = [
  S("home", "Home", "Overview", G, "none",
    () => null, { icon: "h" }),
  S("intake", "Intake", "Deals", G, "deal",
    () => null),
  S("spread", "Spreading", "Deals", G, "deal",
    () => null),
  S("limits", "Limits", "Book", G, "book",
    () => null),
  S("notfound", "Not found", "Shell", G, "none",
    () => null, { nav: false }),
];
`;
export function model() {
  const tab = (key, extra = {}) => ({ key, ...extra });
  const groups = [{ workbench: "wb-deal", tabs: [tab("intake"), tab("spread"), tab("limits", { embed: true, label: "Limits" })] }];
  const S = {
    JOURNEY: { home: "mywork", intake: "origination", spread: "origination", limits: "origination", notfound: "shell" },
    RETIRED_HUBS: { "stage-origination": "origination" },
    CASE_WIDE: new Set(),
    STAGES: [{ key: "origination", landing: "intake", groups, tabs: groups.flatMap((g) => g.tabs) }],
    isStageKey: (p) => p === "origination",
    stageDef(p) { return S.STAGES.find((s) => s.key === p); },
    isHubKey: (k) => k.startsWith("stage-"),
  };
  const W = {
    WORKBENCH_PREFIX: "wb-",
    WORKBENCH_TIERS: ["Deal Stages", "Book"],
    OUTSIDE_WORKBENCHES: new Set(["home"]),
    WORKBENCHES: [
      { key: "wb-deal", tier: "Deal Stages", tabs: [tab("intake"), tab("spread")], split: { left: ["intake"], right: ["spread"] } },
      { key: "wb-book", tier: "Book", tabs: [tab("limits")] },
    ],
  };
  return { S, W };
}
