-- A committee decision's sanction record is the ROUND that decided it, not whatever round the gate
-- stage happens to hold now.
--
-- The engine scopes an approval round to ONE ENTRY of the gate stage (WorkflowApproval.entryStamp =
-- the stage's enteredAt as epoch millis). A send-back to, or past, the approval stage re-enters it
-- with a fresh stamp, so the stage's CURRENT round is empty after a decision has already been
-- taken. Reading /votes from the current round therefore returned [] for a DECIDED committee
-- decision. This records which round decided it, so /votes reads that round from the engine's
-- append-only approval history instead.
--
-- Version: decision-service's highest migration is V98.50, so this takes V98.60 — strictly above
-- that floor. out-of-order is false and validate-on-migrate is true, so a version sorting below an
-- applied one is a hard startup failure; the service also carries V97, which permanently burns
-- everything beneath it.
--
-- Shape: two NULLABLE ADD COLUMNs — no DDL default is needed (SQLite only refuses ADD COLUMN NOT NULL
-- without a default on a populated table) and no table rebuild, so both tables keep every existing
-- column and index.

-- NULL is the truthful value for every existing row: a single-approver decision has no round, a
-- pre-engine committee decision has no engine round, and a committee decision finalised between
-- V98.50 and this version did not record which round decided it. `votes(..)` reads a NULL as "keep
-- the pre-V98.60 behaviour" (the gate's current round) rather than inventing a stamp.
ALTER TABLE credit_decisions ADD COLUMN deciding_entry_stamp bigint;

-- The structured conditions of sanction (code / title / facilityRef / mandatory) a committee vote
-- carried. The engine's approval row holds free-text conditions only, so without this a member's
-- structured conditions were applied only if that member happened to cast the quorum-meeting vote —
-- an earlier member's CONDITIONAL_APPROVE could finalise with its conditions in no register at all.
-- NULL on every existing row: those votes' structured conditions were never recorded anywhere, and
-- an empty list would claim they had none.
ALTER TABLE committee_votes ADD COLUMN conditions_precedent varchar(4000);
