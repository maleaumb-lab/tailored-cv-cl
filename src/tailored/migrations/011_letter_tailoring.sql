-- Write a cover letter for a job ad: a tailoring can make a letter too ("Cover letter" or
-- "Both"). result_document_id stays the résumé it made; the letter has its own link. What the
-- user chose (résumé, letter or both) is kept in inputs_json, so older rows read as résumés.
ALTER TABLE tailorings ADD COLUMN letter_document_id TEXT;

CREATE INDEX tailorings_by_letter ON tailorings(profile_id, letter_document_id);
