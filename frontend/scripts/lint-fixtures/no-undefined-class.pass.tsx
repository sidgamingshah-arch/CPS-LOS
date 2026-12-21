// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
const html = '<div className="table">print markup</div>'; // a string, not an element
export const A = () => (
  <div>
    <div className="err notice" />
    <div className="badge err" />
    <div className="rowlink" />
    <span className="label strong" />
    <span className="prov" />
    <div className={cls} />
    {/* <div className="table" /> in a comment */}
  </div>
);
