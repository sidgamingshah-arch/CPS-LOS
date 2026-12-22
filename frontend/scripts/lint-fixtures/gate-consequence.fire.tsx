// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <GateButton onClick={() => api.decision.route(ref)}>Route</GateButton> {/* @fire */}
    <GateButton onClick={go}>Confirm spread</GateButton> {/* @fire */}
    <GateButton onClick={() => disbursement.authorize(id)}>Authorize drawdown</GateButton> {/* @fire */}
  </div>
);
