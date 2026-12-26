-- Theme O (BDB week 4, lane c): a generated document's languages and its language note (PostgreSQL twin).
-- Both nullable: an English document keeps NULL in both, so its JSON gains no key.
ALTER TABLE generated_documents ADD COLUMN languages text;
ALTER TABLE generated_documents ADD COLUMN language_note text;
