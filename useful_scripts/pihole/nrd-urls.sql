-- Run with sqlite3 -bail and :rollback bound to 0 (forward) or 1 (rollback).
-- BEGIN IMMEDIATE excludes concurrent writers until every guard and update passes.
PRAGMA busy_timeout = 5000;
BEGIN IMMEDIATE;
CREATE TEMP TABLE nrd_mapping(old TEXT, new TEXT);
INSERT INTO nrd_mapping
SELECT 'https://raw.githubusercontent.com/hagezi/dns-blocklists/main/adblock/' || column1,
       'https://raw.githubusercontent.com/hagezi/nrd/main/adblock/' || column1
FROM (VALUES ('nrd7.txt'), ('nrd14-8.txt'), ('nrd21-15.txt'), ('nrd28-22.txt'), ('nrd35-29.txt'));
CREATE TEMP TABLE nrd_guard(ok INTEGER NOT NULL CHECK(ok = 1));
INSERT INTO nrd_guard VALUES (:rollback IN (0, 1));
-- Exactly one block row per band, at either address. Any duplicate, including
-- an allow row at either address, is a collision: never delete or merge it.
INSERT INTO nrd_guard
SELECT (SELECT count(*) FROM adlist WHERE address IN (m.old, m.new)) = 1
   AND (SELECT count(*) FROM adlist WHERE address IN (m.old, m.new) AND type = 0) = 1
FROM nrd_mapping AS m;
UPDATE adlist
SET address = (SELECT CASE :rollback WHEN 0 THEN m.new ELSE m.old END
               FROM nrd_mapping AS m
               WHERE adlist.address = CASE :rollback WHEN 0 THEN m.old ELSE m.new END)
WHERE type = 0 AND address IN
    (SELECT CASE :rollback WHEN 0 THEN old ELSE new END FROM nrd_mapping);
-- Native date_modified trigger is intentionally retained; all other fields and
-- adlist_by_group remain untouched. A second invocation performs no UPDATE.
DROP TABLE nrd_guard;
DROP TABLE nrd_mapping;
COMMIT;
