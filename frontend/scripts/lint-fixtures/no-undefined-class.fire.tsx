// ui-contract-lint fixture (scripts/ui-contract-lint.selftest.mjs). Never compiled or linted as source.
// A line carrying the fire marker must be reported for the fixture's rule; no other line may be.
export const A = () => (
  <div>
    <div className="table" /> {/* @fire */}
    <div className={`tbl ${x}`} /> {/* @fire */}
    <div className={"grid2"} /> {/* @fire */}
    <div className="err" /> {/* @fire */}
    <div className="rowlink active" /> {/* @fire */}
    <span className="label" /> {/* @fire */}
    <p className="prov">Source</p> {/* @fire */}
    <div className="gate" /> {/* @fire */}
  </div>
);
