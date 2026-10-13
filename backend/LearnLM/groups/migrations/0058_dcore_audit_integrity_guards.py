"""
D-core pre-PR audit: integrity guards the application layer could not prove.

  F1  A question's GRADED CONTENT (statement, hidden tests, starters,
      wrappers, execution contract) and its `verified_language` cannot change
      while it stays ORACLE_VERIFIED. Every pathway — a pipeline command, the
      shell, a script, a data migration — reaches this trigger. A change in
      the same statement that drops trust is allowed, and so is the documented
      order: demote, repair, re-verify, promote. Before this, a hidden-test
      repair of a trusted question left its trust standing over a suite the
      evidence never saw.

  F5  A version descends from version n-1 OF THE SAME QUESTION. Foreign keys
      are DEFERRABLE INITIALLY DEFERRED, so without this a direct insert could
      parent a "v2" on another question's v1, skip a number, or close a cycle
      inside one transaction.

  F6  A version's artifact links are EXACTLY its manifest: a link must be
      declared in the manifest (checked at insert), and by commit every
      manifest entry must be linked (a deferred constraint trigger). No partial
      version, no artifact attached after the fact.

  F17 An Oracle row or a submission links only a version of ITS OWN
      question (the foreign key alone accepted any version).

  F18 Certification evidence names a runtime identity of its own language.

Additive and reversible; no row is read-modified-written.
"""

from django.db import migrations

TRUSTED_CONTENT_GUARD = """
CREATE OR REPLACE FUNCTION groups_question_trusted_content_guard()
RETURNS trigger AS $$
BEGIN
    IF OLD.trust_state = 'ORACLE_VERIFIED'
       AND NEW.trust_state = 'ORACLE_VERIFIED'
       AND (   NEW.content                    IS DISTINCT FROM OLD.content
            OR NEW.hidden_test_cases          IS DISTINCT FROM OLD.hidden_test_cases
            OR NEW.boilerplate_code           IS DISTINCT FROM OLD.boilerplate_code
            OR NEW.hidden_wrapper_code        IS DISTINCT FROM OLD.hidden_wrapper_code
            OR NEW.execution_contract_version IS DISTINCT FROM OLD.execution_contract_version
            OR NEW.verified_language          IS DISTINCT FROM OLD.verified_language)
    THEN
        RAISE EXCEPTION 'question % is ORACLE_VERIFIED: its graded content and '
                        'verified language cannot change while it is trusted; '
                        'demote it first (D-core audit F1)', OLD.id
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_question_trusted_content_trg
BEFORE UPDATE ON groups_question
FOR EACH ROW EXECUTE FUNCTION groups_question_trusted_content_guard();
"""

DROP_TRUSTED_CONTENT_GUARD = """
DROP TRIGGER IF EXISTS groups_question_trusted_content_trg ON groups_question;
DROP FUNCTION IF EXISTS groups_question_trusted_content_guard();
"""

VERSION_LINEAGE = """
CREATE OR REPLACE FUNCTION groups_questionversion_lineage()
RETURNS trigger AS $$
DECLARE
    parent_question integer;
    parent_number   integer;
BEGIN
    IF NEW.number = 1 THEN
        IF NEW.parent_id IS NOT NULL THEN
            RAISE EXCEPTION 'version 1 of question % cannot have a parent '
                            '(D-core audit F5)', NEW.question_id
                  USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    SELECT question_id, number INTO parent_question, parent_number
      FROM groups_questionversion WHERE id = NEW.parent_id;
    IF NOT FOUND
       OR parent_question IS DISTINCT FROM NEW.question_id
       OR parent_number <> NEW.number - 1 THEN
        RAISE EXCEPTION 'version % of question % must descend from version % '
                        'of the same question (D-core audit F5)',
                        NEW.number, NEW.question_id, NEW.number - 1
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_questionversion_lineage_trg
BEFORE INSERT ON groups_questionversion
FOR EACH ROW EXECUTE FUNCTION groups_questionversion_lineage();
"""

DROP_VERSION_LINEAGE = """
DROP TRIGGER IF EXISTS groups_questionversion_lineage_trg
    ON groups_questionversion;
DROP FUNCTION IF EXISTS groups_questionversion_lineage();
"""

MANIFEST_LINKS = """
CREATE OR REPLACE FUNCTION groups_questionversionartifact_declared()
RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
          FROM groups_questionversion v,
               jsonb_array_elements(COALESCE(v.manifest -> 'artifacts',
                                             '[]'::jsonb)) a
         WHERE v.id = NEW.version_id
           AND a ->> 'role' = NEW.role
           AND a ->> 'language' = NEW.language
           AND a ->> 'digest' = NEW.artifact_id) THEN
        RAISE EXCEPTION 'artifact link (%, %, %) is not declared in the '
                        'manifest of version % (D-core audit F6)',
                        NEW.role, NEW.language, NEW.artifact_id, NEW.version_id
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_questionversionartifact_declared_trg
BEFORE INSERT ON groups_questionversionartifact
FOR EACH ROW EXECUTE FUNCTION groups_questionversionartifact_declared();

CREATE OR REPLACE FUNCTION groups_questionversion_complete()
RETURNS trigger AS $$
DECLARE
    unlinked integer;
BEGIN
    SELECT count(*) INTO unlinked
      FROM jsonb_array_elements(COALESCE(NEW.manifest -> 'artifacts',
                                         '[]'::jsonb)) a
     WHERE NOT EXISTS (
        SELECT 1 FROM groups_questionversionartifact l
         WHERE l.version_id = NEW.id
           AND l.role = a ->> 'role'
           AND l.language = a ->> 'language'
           AND l.artifact_id = a ->> 'digest');
    IF unlinked > 0 THEN
        RAISE EXCEPTION 'version % would commit with % manifest artifact(s) '
                        'unlinked (D-core audit F6)', NEW.id, unlinked
              USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER groups_questionversion_complete_trg
AFTER INSERT ON groups_questionversion
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION groups_questionversion_complete();
"""

DROP_MANIFEST_LINKS = """
DROP TRIGGER IF EXISTS groups_questionversion_complete_trg
    ON groups_questionversion;
DROP FUNCTION IF EXISTS groups_questionversion_complete();
DROP TRIGGER IF EXISTS groups_questionversionartifact_declared_trg
    ON groups_questionversionartifact;
DROP FUNCTION IF EXISTS groups_questionversionartifact_declared();
"""


CROSS_LINKS = """
CREATE OR REPLACE FUNCTION groups_version_of_same_question()
RETURNS trigger AS $$
BEGIN
    IF NEW.question_version_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM groups_questionversion v
         WHERE v.id = NEW.question_version_id
           AND v.question_id = NEW.question_id) THEN
        RAISE EXCEPTION '% row links version % of a different question '
                        '(D-core audit F17)', TG_TABLE_NAME,
                        NEW.question_version_id
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_oracleexecution_version_question_trg
BEFORE INSERT ON groups_oracleexecution
FOR EACH ROW EXECUTE FUNCTION groups_version_of_same_question();

-- A row trigger on the partitioned parent: PostgreSQL 13+ clones it onto
-- every partition, including partitions attached later.
CREATE TRIGGER groups_codesubmission_version_question_trg
BEFORE INSERT OR UPDATE OF question_version_id, question_id
ON groups_codesubmission
FOR EACH ROW EXECUTE FUNCTION groups_version_of_same_question();

CREATE OR REPLACE FUNCTION groups_certification_runtime_language()
RETURNS trigger AS $$
BEGIN
    IF NEW.runtime_identity_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM groups_runtimeidentity r
         WHERE r.id = NEW.runtime_identity_id
           AND r.language_key = NEW.language) THEN
        RAISE EXCEPTION 'certification evidence for % names a runtime of '
                        'another language (D-core audit F18)', NEW.language
              USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER groups_certificationevidence_runtime_language_trg
BEFORE INSERT ON groups_certificationevidence
FOR EACH ROW EXECUTE FUNCTION groups_certification_runtime_language();
"""

DROP_CROSS_LINKS = """
DROP TRIGGER IF EXISTS groups_certificationevidence_runtime_language_trg
    ON groups_certificationevidence;
DROP FUNCTION IF EXISTS groups_certification_runtime_language();
DROP TRIGGER IF EXISTS groups_codesubmission_version_question_trg
    ON groups_codesubmission;
DROP TRIGGER IF EXISTS groups_oracleexecution_version_question_trg
    ON groups_oracleexecution;
DROP FUNCTION IF EXISTS groups_version_of_same_question();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('groups', '0057_dcore_phase3_versions_and_evidence'),
    ]

    operations = [
        migrations.RunSQL(TRUSTED_CONTENT_GUARD, DROP_TRUSTED_CONTENT_GUARD),
        migrations.RunSQL(VERSION_LINEAGE, DROP_VERSION_LINEAGE),
        migrations.RunSQL(MANIFEST_LINKS, DROP_MANIFEST_LINKS),
        migrations.RunSQL(CROSS_LINKS, DROP_CROSS_LINKS),
    ]
