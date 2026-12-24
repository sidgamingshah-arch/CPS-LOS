-- U2 lane e: the fingerprint of the charges a generated document naming the charges_schedule clause was generated on
-- (PostgreSQL twin). Its confirm refuses 409 CHARGES_MOVED when the charges now differ. Nullable: every existing
-- document, and every one that does not weave the charges, keeps NULL, so its JSON gains no key.
ALTER TABLE generated_documents ADD COLUMN charges_fingerprint text;
