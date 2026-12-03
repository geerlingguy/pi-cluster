"""Exercise the reviewed SQL through SQLite, without a cluster."""
import pathlib
import sqlite3
import unittest

OLD = 'https://raw.githubusercontent.com/hagezi/dns-blocklists/main/adblock/'
NEW = 'https://raw.githubusercontent.com/hagezi/nrd/main/adblock/'
NAMES = ('nrd7.txt', 'nrd14-8.txt', 'nrd21-15.txt', 'nrd28-22.txt', 'nrd35-29.txt')


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE adlist(id INTEGER PRIMARY KEY, address TEXT, type INTEGER,
                enabled INTEGER, comment TEXT, date_added INTEGER, date_modified INTEGER,
                UNIQUE(address,type));
            CREATE TABLE adlist_by_group(adlist_id INTEGER, group_id INTEGER);
            CREATE TRIGGER modified AFTER UPDATE OF address ON adlist BEGIN
                UPDATE adlist SET date_modified=date_modified+1 WHERE id=NEW.id;
            END;
        ''')
        for i, name in enumerate((*NAMES, 'unrelated.txt')):
            self.db.execute('INSERT INTO adlist VALUES (?,?,?,?,?,?,?)',
                            (i, OLD + name, 0, i % 2, 'keep', 123, 456))
            self.db.executemany('INSERT INTO adlist_by_group VALUES (?,?)', [(i, 0), (i, 2)])
        self.db.commit()

    def run_sql(self, rollback=False):
        sql = pathlib.Path(__file__).with_name('nrd-urls.sql').read_text()
        # sqlite3 CLI parameters are bound by SQLite; emulate that binding locally.
        self.db.execute('CREATE TEMP TABLE direction(rollback INTEGER)')
        self.db.execute('INSERT INTO direction VALUES (?)', (int(rollback),))
        self.db.commit()
        try:
            self.db.executescript(sql.replace(':rollback', '(SELECT rollback FROM direction)'))
        except sqlite3.DatabaseError:
            self.db.rollback()
            raise
        finally:
            self.db.execute('DROP TABLE direction')

    def rows(self):
        return self.db.execute('SELECT * FROM adlist ORDER BY id').fetchall()

    def test_forward_preserves_identity_policy_groups_and_is_repeatable(self):
        before = self.rows()
        groups = self.db.execute('SELECT * FROM adlist_by_group').fetchall()
        self.run_sql()
        after = self.rows()
        for old, new in zip(before[:5], after[:5]):
            self.assertEqual(new, (old[0], NEW + NAMES[old[0]], *old[2:6], old[6] + 1))
        self.assertEqual(after[5], before[5])
        self.assertEqual(self.db.execute('SELECT * FROM adlist_by_group').fetchall(), groups)
        self.run_sql()
        self.assertEqual(self.rows(), after)
        self.run_sql(rollback=True)
        self.assertEqual([r[:6] for r in self.rows()], [r[:6] for r in before])

    def test_collision_or_missing_band_aborts_all_updates(self):
        for scenario in ('collision', 'missing', 'wrong_type'):
            with self.subTest(scenario=scenario):
                self.setUp()
                if scenario == 'collision':
                    self.db.execute('INSERT INTO adlist VALUES (100,?,1,1,NULL,1,1)', (NEW + NAMES[4],))
                elif scenario == 'missing':
                    self.db.execute('DELETE FROM adlist WHERE id=4')
                else:
                    self.db.execute('UPDATE adlist SET type=1 WHERE id=4')
                self.db.commit()
                before = self.rows()
                with self.assertRaises(sqlite3.DatabaseError):
                    self.run_sql()
                self.assertEqual(self.rows(), before)


if __name__ == '__main__':
    unittest.main()
