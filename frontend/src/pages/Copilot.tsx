import CopilotPanel from "../CopilotPanel";
import { CAPABILITY_CONTROLS } from "../screens";
import { Card, NavLink, Notice, PageHeader, useAiCapability } from "../ui";

/**
 * Credit Intel — the page form of the copilot. The governance story (scoped, grounded, non-binding,
 * audited) lives once, in the registry info behind the header's InfoDot; the panel carries the one
 * shared flow "CREDIT INTEL ANSWERS → HUMAN ACTS", whose left half follows the answer's own
 * llmDrafted flag (NOT STATED until an answer states one). Scope follows the shell's active deal,
 * with This deal | Whole book tabs.
 */
const CAPABILITY = CAPABILITY_CONTROLS["copilot.ask"];

export default function Copilot() {
  const on = useAiCapability(CAPABILITY);
  return (
    <div className="stack">
      <PageHeader lanes={["ai", "human"]} aiCapability={CAPABILITY} />
      {on ? (
        <Card title="Ask a question" sub="Answers cite the service they read; anything credit-consequential routes to the gated workflow and a named human.">
          <CopilotPanel />
        </Card>
      ) : (
        <Notice kind="warn" title="Credit Intel is switched off">
          AI capability {CAPABILITY} is switched off — see{" "}
          <NavLink to="governance" opts={{ focus: `capability:${CAPABILITY}` }}>AI Governance</NavLink>.
        </Notice>
      )}
    </div>
  );
}
