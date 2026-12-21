/**
 * The dialog and table scenarios of the stack-free harness (e2e/stackfree_dialogs.mjs): the REAL ui.tsx primitives —
 * Modal, QuickCreate, the confirm dialog, the command palette, DataTable and GateButton — mounted with their own
 * props; window hooks let the suite release a busy action and read a CSV export.
 */
import React, { useState } from "react";
import {
  Button, DataTable, DatePicker, Field, GateButton, Modal, ProvenanceBadge, QuickCreate, useConfirm, type Col,
} from "../../src/ui";
import CommandPalette from "../../src/CommandPalette";
import { setNomenclature } from "../../src/nomenclature";

const w = window as any;
/** A promise the suite settles from outside (window.__release[name]()). */
function gate(name: string): Promise<void> {
  return new Promise((resolve) => { (w.__release ??= {})[name] = resolve; });
}

export function DialogScenario() {
  const [modal, setModal] = useState(false);
  const [modalBusy, setModalBusy] = useState(false);
  const [dateModal, setDateModal] = useState(false);
  const [date, setDate] = useState("");
  const [palette, setPalette] = useState(false);
  const [locked, setLocked] = useState(false);
  const confirm = useConfirm();
  w.__dialogState = { modal, modalBusy, palette, dateModal, locked };
  return (
    <div className="stack">
      <Button className="open-modal" onClick={() => setModal(true)}>Open modal</Button>
      <Button className="open-date-modal" onClick={() => setDateModal(true)}>Open date modal</Button>
      <Button className="open-palette" onClick={() => setPalette(true)}>Open palette</Button>
      <Button className="open-locked" onClick={() => setLocked(true)}>Open locked</Button>
      <QuickCreate title="Quick harness record" sub="Creates nothing: the suite releases it."
        fields={[{ name: "name", label: "Name", required: true }, { name: "note", label: "Note", type: "textarea" }]}
        onSubmit={async (v) => { w.__qcSubmitted = v; await gate("qc"); }} />
      {modal && (
        <Modal title="Harness modal" sub="A dialog with fields and a busy confirm." onClose={() => setModal(false)}
          footer={<>
            <Button kind="subtle" className="m-cancel" onClick={() => setModal(false)} disabled={modalBusy}>Cancel</Button>
            <Button className="m-confirm" busy={modalBusy} onClick={async () => {
              setModalBusy(true);
              await gate("modal");
              setModalBusy(false);
              setModal(false);
            }}>Confirm</Button>
            <Button kind="subtle" className="m-ask" onClick={() => { void confirm({ title: "Nested confirm", confirmLabel: "Yes" }).then((r) => { w.__nested = r; }); }}>Ask</Button>
          </>}>
          <Field label="First field"><input className="m-first" /></Field>
          <Field label="Second field"><input className="m-second" /></Field>
        </Modal>
      )}
      {dateModal && (
        <Modal title="Date modal" onClose={() => setDateModal(false)}>
          <Field label="Due date"><DatePicker value={date} onChange={setDate} ariaLabel="Due date" /></Field>
        </Modal>
      )}
      {locked && (
        <Modal title="Locked modal" dismissable={false} onClose={() => setLocked(false)}
          footer={<Button className="l-done" onClick={() => setLocked(false)}>Done</Button>}>
          <p>Only Done closes this.</p>
        </Modal>
      )}
      <CommandPalette open={palette} onClose={() => setPalette(false)} onPick={(v) => { w.__picked = v; }}
        screens={[{ section: "Screens", key: "deals", label: "Deals" }, { section: "Screens", key: "counterparties", label: "Counterparties" }]} />
    </div>
  );
}

type Row = { id: number; name: string; amount: number; pan: string; drafted: boolean | null };
const ROWS: Row[] = Array.from({ length: 23 }, (_, i) => ({
  id: i + 1,
  name: `Borrower ${String.fromCharCode(65 + (i * 7) % 26)}${i}`,
  amount: ((i * 37) % 23) * 1000 + 500,
  pan: `ABCDE${String(1000 + i).padStart(4, "0")}F`,
  drafted: i % 3 === 0 ? true : i % 3 === 1 ? false : null,
}));

export function TableScenario() {
  // The bank's name for a term (Master Data → Nomenclature): "Counterparty" reads "Customer" on the header and in CSV.
  useState(() => { setNomenclature([{ payload: { term: "Counterparty", label: "Customer" } }]); return 0; });
  const cols: Col<Row>[] = [
    { key: "name", header: "Counterparty" },
    { key: "amount", header: "Amount", align: "right" },
    { key: "pan", header: "PAN" },
    { key: "drafted", header: "Provenance", sortable: false, filterable: false, csv: false,
      render: (r) => (r.drafted == null ? <span className="muted">PROVENANCE NOT STATED</span> : <ProvenanceBadge modelDrafted={r.drafted} />) },
  ];
  return (
    <div className="stack">
      <DataTable id="harness-table" columns={cols} rows={ROWS} rowKey={(r) => String(r.id)} initialPageSize={10} />
      <span className="gates">
        <GateButton allowed={false} reason="Segregation of duties: you prepared this record, so someone else approves it." onClick={() => { w.__gateClicked = true; }}>Approve</GateButton>
        <GateButton allowed onClick={() => { w.__gateOk = (w.__gateOk ?? 0) + 1; }}>Record</GateButton>
      </span>
    </div>
  );
}
