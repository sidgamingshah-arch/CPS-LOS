/**
 * Theme T2 — the commodity Murabaha sequence of a deal, on the Deal Workspace.
 *
 * The view is decision-service's own (GET /decision/api/commodity-murabaha/{ref}): every step with its evidence, the
 * next step, and every precondition with the read it came from. The card renders it and never re-derives a rule. The
 * buttons show why the signed-in person may not act BEFORE the click (treasury orders, never the RM of record; the sale
 * is recorded by credit / CAD operations, never the purchase initiator or the RM of record); the server re-checks every
 * rule, including the Sharia rule that the bank owns the commodity before it sells it.
 */
import { commodity, fmt, type CommodityFacilityView, type CommodityMurabahaView, type CommodityPrecondition,
  type CommodityStep, type CommodityTradeView } from "../api";
import { useApp } from "../app-context";
import { sameActor } from "../authz";
import {
  Card, DataTable, DeterministicBadge, ErrorState, GateButton, HumanBadge, KeyValue, LoadingState, Notice, RefusalNotice,
  StatusChip, useAction, useAsync, type Col, type Tone,
} from "../ui";

const TRADE_LABEL: Record<string, string> = {
  ORDERED: "Ordered — awaiting the broker",
  SEND_FAILED: "Order not delivered",
  ACCEPTED: "Accepted by the broker",
  REJECTED: "Rejected by the broker",
  PURCHASED: "Purchase confirmed",
  OWNED: "Owned by the bank",
  FROZEN: "Frozen — a confirmation differed",
  SOLD: "Sold to the customer",
  CANCELLED: "Cancelled",
};
const TRADE_TONE: Record<string, Tone> = {
  ORDERED: "info", SEND_FAILED: "warn", ACCEPTED: "info", REJECTED: "bad", PURCHASED: "info", OWNED: "info",
  FROZEN: "bad", SOLD: "ok", CANCELLED: "neutral",
};
const STEP_LABEL: Record<string, string> = {
  PURCHASE_ORDERED: "Purchase ordered",
  ORDER_ACCEPTED: "Order accepted",
  ORDER_REJECTED: "Order rejected",
  PURCHASE_CONFIRMED: "Purchase confirmed",
  OWNERSHIP_TRANSFERRED: "Ownership transferred",
  CONFIRMATION_DIFFERS: "Confirmation differs",
  SOLD_TO_CUSTOMER: "Sold to the customer",
  CANCELLED: "Cancelled",
  SEND_FAILED: "Order not delivered",
  ORDER_ANSWER_NOT_APPLIED: "Broker answer not applied",
};
const OPEN = new Set(["ORDERED", "SEND_FAILED", "ACCEPTED", "PURCHASED", "OWNED", "FROZEN"]);

const notStated = <span className="muted">Not stated</span>;
const minReason = (v: unknown) => (String(v ?? "").trim().length < 10 ? "Give the reason (at least 10 characters)" : null);

function holds(roles: string[], ...need: string[]): boolean {
  return roles.length === 0 || need.some((r) => roles.includes(r));
}

/** Why the signed-in person may not order the purchase now, or null. */
export function purchaseBlock(view: CommodityMurabahaView, f: CommodityFacilityView, actor: string, roles: string[]): string | null {
  if (!actor) return "Sign in as a named person first";
  if (f.nextStep.step !== "PURCHASE") return f.nextStep.reason;
  if (!holds(roles, "TREASURY_OPS")) return `You (${actor}) do not hold TREASURY_OPS — treasury orders the commodity purchase`;
  if (view.rmOfRecord && sameActor(actor, view.rmOfRecord)) {
    return `You (${actor}) are the RM of record of this deal — the commodity trade is the bank's operations' act (SoD · RM ≠ TRADER)`;
  }
  if (!view.brokers || view.brokers.length === 0) {
    return view.brokersReason || "No approved commodity broker is held in the COMMODITY_BROKER register";
  }
  return null;
}

/** Why the signed-in person may not act on a treasury step of the trade (re-send, fetch, cancel), or null. */
export function treasuryBlock(view: CommodityMurabahaView, actor: string, roles: string[]): string | null {
  if (!actor) return "Sign in as a named person first";
  if (!holds(roles, "TREASURY_OPS")) return `You (${actor}) do not hold TREASURY_OPS`;
  if (view.rmOfRecord && sameActor(actor, view.rmOfRecord)) {
    return `You (${actor}) are the RM of record of this deal (SoD · RM ≠ TRADER)`;
  }
  return null;
}

/** Why the signed-in person may not record the sale to the customer, or null. */
export function saleBlock(view: CommodityMurabahaView, t: CommodityTradeView, actor: string, roles: string[]): string | null {
  if (!actor) return "Sign in as a named person first";
  if (t.status === "FROZEN") return "A confirmation differed — the trade is frozen and cannot be sold";
  if (t.status !== "OWNED") {
    return "The bank does not own the commodity yet — the broker's ownership transfer must be landed before the sale (the Sharia rule)";
  }
  if (!holds(roles, "CREDIT_OPS", "CAD_OPS")) return `You (${actor}) do not hold CREDIT_OPS or CAD_OPS — operations record the sale`;
  if (sameActor(actor, t.createdBy)) {
    return `You (${actor}) ordered this purchase — a different person records the sale (SoD · PURCHASER ≠ SELLER)`;
  }
  if (view.rmOfRecord && sameActor(actor, view.rmOfRecord)) {
    return `You (${actor}) are the RM of record of this deal (SoD · RM ≠ SELLER)`;
  }
  return null;
}

/** The facility amount of record, compact through `fmt.money` in its own currency; Not stated without both. */
function facilityMoney(amount: unknown, currency: unknown) {
  const n = amount == null || amount === "" ? NaN : Number(amount);
  if (!Number.isFinite(n) || !currency) return notStated;
  return <span className="num">{fmt.money(n, String(currency))}</span>;
}

/**
 * A trade or step figure exactly as the server stated it, grouped, with its currency: the digits after the point are
 * kept as given (never rounded to 0 dp, never re-scaled). Not stated without a figure or a currency.
 */
export function exactMoney(amount: unknown, currency: unknown): string | null {
  if (amount == null || amount === "" || !currency) return null;
  const text = String(amount).trim();
  const m = /^(-?)(\d+)(\.\d+)?$/.exec(text);
  if (m) return `${m[1]}${m[2].replace(/\B(?=(\d{3})+(?!\d))/g, ",")}${m[3] ?? ""} ${String(currency)}`;
  const n = Number(text);
  return Number.isFinite(n) ? `${n.toLocaleString("en-US", { maximumFractionDigits: 20 })} ${String(currency)}` : null;
}

function money(amount: unknown, currency: unknown) {
  const s = exactMoney(amount, currency);
  return s == null ? notStated : <span className="num">{s}</span>;
}

function PreconditionsTable({ rows, id }: { rows: CommodityPrecondition[]; id: string }) {
  const cols: Col<CommodityPrecondition>[] = [
    { key: "key", header: "Precondition", render: (r) => r.key.replace(/_/g, " ").toLowerCase() },
    { key: "met", header: "State", render: (r) => r.met === true
      ? <StatusChip status="MET" tone="ok" label="Met" />
      : r.met === false ? <StatusChip status="NOT_MET" tone="warn" label="Not met" />
        : <StatusChip status="NOT_STATED" tone="neutral" label="Not stated" /> },
    { key: "reason", header: "Why", render: (r) => r.reason || notStated },
    { key: "source", header: "Read from", render: (r) => <span className="muted">{r.source}</span> },
  ];
  return <DataTable id={id} minimal rows={rows} columns={cols} rowKey={(r) => r.key} />;
}

function StepsTable({ rows, id }: { rows: CommodityStep[]; id: string }) {
  const cols: Col<CommodityStep>[] = [
    { key: "step", header: "Step", render: (r) => STEP_LABEL[r.step] ?? r.step },
    { key: "actor", header: "By", render: (r) => (r.actor ? <span className="ref">{r.actor}</span> : notStated) },
    { key: "recordedAt", header: "Recorded", render: (r) => (r.recordedAt ? fmt.dateTime(r.recordedAt) : notStated) },
    { key: "brokerStatedAt", header: "Broker's time", render: (r) => (r.brokerStatedAt ? fmt.dateTime(r.brokerStatedAt)
      : <span className="muted">—</span>) },
    { key: "price", header: "Figures", render: (r) => (r.price != null || r.quantity != null
      ? <span>{[r.quantity != null ? `${r.quantity}${r.unit ? ` ${r.unit}` : ""}` : null,
        r.price != null ? (exactMoney(r.price, r.currency) ?? `${String(r.price)} (currency not stated)`) : null].filter(Boolean).join(" · ")}</span>
      : <span className="muted">—</span>) },
    { key: "evidenceDocumentId", header: "Evidence", render: (r) => (r.evidenceDocumentId != null
      ? <span className="ref" title={r.evidenceSha256 ? `sha256 ${r.evidenceSha256}` : undefined}>{`Document #${r.evidenceDocumentId}`}</span>
      : <span className="muted">—</span>) },
    { key: "detail", header: "Detail", render: (r) => r.detail || r.note || <span className="muted">—</span> },
  ];
  return <DataTable id={id} minimal rows={rows} columns={cols} rowKey={(r) => String(r.stepId)} />;
}

export function CommodityMurabahaPanel({ view, actor, roles, busy, onPurchase, onResend, onFetch, onSale, onCancel }: {
  view: CommodityMurabahaView; actor: string; roles: string[]; busy?: boolean;
  onPurchase: (f: CommodityFacilityView) => void; onResend: (t: CommodityTradeView) => void;
  onFetch: (t: CommodityTradeView) => void; onSale: (t: CommodityTradeView) => void; onCancel: (t: CommodityTradeView) => void;
}) {
  const tb = treasuryBlock(view, actor, roles);
  return (
    <div data-commodity-card={view.status}>
      <KeyValue keyPrefix="commodity" items={[
        ["RM of record", view.rmOfRecord ? <span className="ref">{view.rmOfRecord}</span> : (view.rmOfRecordReason || "Not stated")],
        ["Approved brokers", view.brokers == null ? (view.brokersReason || "Not stated")
          : view.brokers.length === 0 ? "None held"
            : view.brokers.map((b) => `${b.name} (${b.code})${b.egressAllowed ? "" : " — host not on the BROKER egress list"}`).join("; ")],
      ]} />
      {view.facilities.map((f) => {
        const latest = f.trades.length > 0 ? f.trades[f.trades.length - 1] : null;
        const open = latest && OPEN.has(latest.status) ? latest : null;
        const pb = purchaseBlock(view, f, actor, roles);
        const sb = open ? saleBlock(view, open, actor, roles) : "No open trade";
        // Ownership passed once an OWNERSHIP_TRANSFERRED step landed, whatever the status (a later differing
        // confirmation can freeze an owned trade); the server refuses a cancel then.
        const ownedOrSold = open && (open.status === "OWNED" || open.status === "SOLD"
          || (open.steps ?? []).some((s) => s.step === "OWNERSHIP_TRANSFERRED"));
        return (
          <div key={f.facilityRef} data-commodity-facility={f.facilityRef} data-next-step={f.nextStep.step}>
            <div className="row">
              <span className="ref">{f.facilityRef}</span>
              <span className="muted">{f.facilityType}</span>
              {facilityMoney(f.amount, f.currency)}
              {latest ? <StatusChip status={latest.status} tone={TRADE_TONE[latest.status] ?? "neutral"}
                label={TRADE_LABEL[latest.status] ?? latest.status} />
                : <StatusChip status="NO_TRADE" tone="neutral" label="No trade yet" />}
            </div>
            <Notice kind={f.nextStep.step === "FROZEN" ? "warn" : "info"} title="Next step">{f.nextStep.reason}</Notice>
            <PreconditionsTable id={`commodity-pre-${f.facilityRef}`} rows={f.preconditions} />
            <div className="row">
              <GateButton allowed={!pb} reason={pb} busy={busy}
                consequence="the order is recorded first, then sent to the broker for the facility amount of record; nothing is sold yet"
                onClick={() => onPurchase(f)}>Order the commodity purchase…</GateButton>
              {open && (open.status === "ORDERED" || open.status === "SEND_FAILED") && (
                <GateButton allowed={!tb} reason={tb} busy={busy} kind="ghost"
                  consequence="the same order (same client order id) is sent again; the broker treats it as one order"
                  onClick={() => onResend(open)}>Re-send the order</GateButton>
              )}
              {open && (open.status === "ACCEPTED" || open.status === "PURCHASED") && (
                <GateButton allowed={!tb} reason={tb} busy={busy}
                  consequence="the broker's answer is stored as evidence first, then each confirmation lands once; a differing one freezes the trade"
                  onClick={() => onFetch(open)}>Fetch the broker's confirmations</GateButton>
              )}
              {open && (
                <GateButton allowed={!sb} reason={sb} busy={busy}
                  consequence="the sale to the customer is recorded at the server's time on the acceptance document; the money gates then allow the facility's release"
                  onClick={() => onSale(open)}>Record the sale to the customer…</GateButton>
              )}
              {open && !ownedOrSold && (
                <GateButton allowed={!tb} reason={tb} busy={busy} kind="ghost"
                  consequence="the trade is closed before ownership passes; Helix does not tell the broker — treasury does, under its own procedure"
                  onClick={() => onCancel(open)}>Cancel the trade…</GateButton>
              )}
            </div>
            {f.trades.map((t) => (
              <div key={t.tradeId} data-commodity-trade={t.tradeId}>
                <KeyValue keyPrefix={`trade-${t.tradeId}`} items={[
                  ["Trade", `#${t.tradeId} (number ${t.tradeNo})`],
                  ["Broker", `${t.brokerCode}${t.brokerOrderRef ? ` · order ${t.brokerOrderRef}` : ""}`],
                  ["Commodity", t.commodity || "Not stated"],
                  ["Amount", money(t.amount, t.currency)],
                  ["Ordered by", t.createdBy ? <span className="ref">{t.createdBy}</span> : "Not stated"],
                ]} />
                <StepsTable id={`commodity-steps-${t.tradeId}`} rows={t.steps} />
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}

export function CommodityMurabahaCard({ reference, refreshKey, onChange }: {
  reference: string; refreshKey?: string; onChange?: () => void;
}) {
  const q = useAsync<CommodityMurabahaView>(() => commodity.view(reference), [reference, refreshKey]);
  const { actor, roles } = useApp();
  const act = useAction();
  if (q.loading && !q.data) return <LoadingState label="Reading the commodity Murabaha trades" />;
  if (q.error) return <ErrorState what="the commodity Murabaha trades" error={q.error} onRetry={q.reload} />;
  if (!q.data || q.data.status === "NOT_APPLICABLE") return null;
  const view = q.data;
  const reload = () => { q.reload(); onChange?.(); };
  const brokerOptions = (view.brokers ?? []).map((b) => ({ code: b.code, label: `${b.name} (${b.code})` }));
  return (
    <Card title="Commodity Murabaha"
      sub="The bank buys the commodity through an approved broker, owns it, and only then sells it to the customer at the deferred sale price of record. The money is released only after the sale."
      right={<span className="row"><DeterministicBadge /><HumanBadge label="HUMAN GATE" /></span>}>
      {act.refusal && <RefusalNotice message={act.refusal} kind={act.refusalKind ?? undefined}
        rule="TREASURY_OPS ORDERS · OPERATIONS SELL · PURCHASER ≠ SELLER · NOT THE RM OF RECORD" />}
      <CommodityMurabahaPanel view={view} actor={actor} roles={roles} busy={act.busy}
        onPurchase={(f) => act.run((i) => commodity.purchase(reference, f.facilityRef, {
          brokerCode: String(i?.brokerCode ?? ""), commodity: String(i?.commodity ?? "").trim(),
          note: String(i?.note ?? "").trim() || undefined,
        }, actor), {
          confirm: {
            title: `Order the commodity purchase for ${f.facilityRef}`, confirmLabel: "Order",
            fields: [
              { name: "brokerCode", label: "Broker", kind: "select", required: true, options: brokerOptions },
              { name: "commodity", label: "Commodity (as the broker's register names it)", required: true },
              { name: "note", label: "Note (optional)", kind: "textarea" },
            ],
          },
          success: "The purchase order is recorded", onDone: reload,
        })}
        onResend={(t) => act.run(() => commodity.resend(t.tradeId, actor), { success: "The order is re-sent", onDone: reload })}
        onFetch={(t) => act.run(() => commodity.fetchConfirmations(t.tradeId, actor),
          { success: "The broker's confirmations are fetched", onDone: reload })}
        onSale={(t) => act.run((i) => commodity.sale(t.tradeId, {
          acceptanceDocumentId: Number(i?.acceptanceDocumentId), note: String(i?.note ?? "").trim() || undefined,
        }, actor), {
          confirm: {
            title: `Record the sale to the customer for trade #${t.tradeId}`, confirmLabel: "Record the sale",
            fields: [
              { name: "acceptanceDocumentId", label: "Customer's acceptance — document number", kind: "number", required: true,
                min: 1, hint: "A document of this application stored after the ownership transfer was recorded" },
              { name: "note", label: "Note (optional)", kind: "textarea" },
            ],
          },
          success: "The sale to the customer is recorded", onDone: reload,
        })}
        onCancel={(t) => act.run((i) => commodity.cancel(t.tradeId, String(i?.reason ?? "").trim(), actor), {
          confirm: {
            title: `Cancel trade #${t.tradeId}`, confirmLabel: "Cancel the trade", tone: "danger",
            fields: [{ name: "reason", label: "Why the trade is cancelled (at least 10 characters)", kind: "textarea",
              required: true, validate: minReason }],
          },
          success: "The trade is cancelled", onDone: reload,
        })} />
    </Card>
  );
}
