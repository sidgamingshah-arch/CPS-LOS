-- Theme O (BDB week 4, lane c): a generated document's languages and its language note.
-- Both nullable: an English document (every one before this migration, and every one generated while no
-- DOCUMENT_LANGUAGE record lists its template) keeps NULL in both, so its JSON gains no key.
ALTER TABLE generated_documents ADD COLUMN languages varchar(255);
ALTER TABLE generated_documents ADD COLUMN language_note varchar(500);
