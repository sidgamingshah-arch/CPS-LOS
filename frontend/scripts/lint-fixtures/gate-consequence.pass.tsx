// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <GateButton onClick={() => api.decision.route(ref)} consequence="Creates a pending decision" nextOwner="Approver">Route</GateButton>
    <GateButton onClick={go}>Authorize</GateButton>
    <GateButton onClick={go}>{label}</GateButton>
    <GateButton onClick={() => api.decision.route(ref)} />
  </div>
);
