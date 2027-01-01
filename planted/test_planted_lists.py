"""Which lists does planted.py refuse? Then it runs no test at all, and says for each list what is wrong."""
import json
import unittest
from pathlib import Path
from test_planted import LIST, MINUS, ONCE, PROTECTED, TIMES, Planted

REFUSED = f"RED: {LIST} is not a valid list in HEAD"


class TheLists(Planted):
    def refused(self, line, entries, files=()):
        with self.subTest(entries=str(entries)[-200:], files=files):
            self.expect(1, [line], entries, files=files)
            self.assertEqual(self.ran(), [])

    def test_an_entry_that_is_not_right(self):
        changes = [{"more": "x"}, {"root": "true"}, {"folder": 5}, {"name": 5}, {"file": "/sums/add.py"}, {"file": "sums/../sums/add.py"},
                   {"folder": "/tmp"}, {"folder": ".."}, {"new": MINUS["old"]}, {"file": "sums/test_add.py"}, {"file": "add_test.py"},
                   {"file": "./tests/add.py"}, {"file": "a/Tests/Add.swift"}, {"file": f"./{LIST}"}, {"ends_with": "passed"},
                   {"ends_with": "skipped"}, {"ends_with": "no answer"}, {"ends_with": "KeyError"},
                   {"ends_with": "too long"}, {"ends_with": 5}, {"name": ONCE["name"]}]
        missing = {field: value for field, value in MINUS.items() if field != "old"}
        for wrong in "no object", missing, *(MINUS | change for change in changes):
            legacy = isinstance(wrong, dict) and isinstance(wrong.get("ends_with"), str) and wrong["ends_with"] != "failed"
            suffix = ": legacy ends_with needs reviewed migration" if legacy else ""
            self.refused(f"{REFUSED}, entry 2{suffix}", [ONCE, wrong, "no object"])
        # Explicit canonical assertion witness remains valid; the third malformed entry must be found.
        self.refused(f"{REFUSED}, entry 3", [ONCE, MINUS | {"ends_with": "failed"}, "no object"])
        for field, twice in ('"name": "minus"', '"name": "minus"'), ('"new": "one - two"', '"new": "0"'):
            self.refused(REFUSED, json.dumps([ONCE, MINUS]).replace(field, f"{twice}, {field}"))

    def test_a_list_that_is_not_right(self):
        for text in "{ not json", "[" * 100000, '{"a": 1}', "[]":
            self.refused(REFUSED, text)
        for name in ".github/planted/list.txt", ".github/planted/more/list.json", ".github/planted":
            self.refused(f"RED: {name} is not a valid list in HEAD", None, {name: [MINUS], PROTECTED: f'files = ["{name}"]'})

    def test_a_list_that_is_a_link_or_another_repository(self):
        """Nobody would protect the file behind it."""
        self.refused("RED: inconclusive startup, copy or cleanup (ValueError)", Path("../../list.json"), {"list.json": [MINUS]})
        self.git("update-index", "--cacheinfo", f"160000,{'1' * 40},{LIST}")
        self.git("commit", "-q", "-m", "another repository")
        self.assertEqual(self.start(), (1, ["RED: inconclusive startup, copy or cleanup (ValueError)"]))

    def test_a_list_that_nobody_protects(self):
        line = f"RED: {PROTECTED} does not name {LIST} in files"
        for page in None, "", "files = [", f'files = "{LIST}"', 'files = ["sums.json"]', f'more = ["{LIST}"]':
            self.refused(line, [MINUS], {PROTECTED: page})
        self.expect(1, [line, f"{REFUSED}, entry 1"], ["no object"], files={PROTECTED: None})

    def test_two_lists(self):
        more = ".github/planted/größe.json"
        page = {PROTECTED: f'files = ["{LIST}", "{more}"]'}
        want = [f"noticed minus | {MINUS['test']}", f"noticed only once | {ONCE['test']}", "2 of 2 planted mistakes are noticed"]
        self.expect(0, want, [ONCE], files=page | {more: [MINUS]})
        self.refused(f"{REFUSED}, entry 2", [ONCE, MINUS], page | {more: [TIMES | {"name": "minus"}]})  # two with one name

    def test_no_list(self):
        self.assertEqual(self.start(), (1, ["RED: inconclusive startup, copy or cleanup (CalledProcessError)"]))  # there is no commit yet
        self.expect(0, ["no list of planted mistakes, because there is no .github/planted"], None, files={PROTECTED: None})

    def test_root_on_another_machine(self):
        entries = [ONCE, MINUS | {"root": True}, TIMES | {"root": True}]
        # Local list validation must still give the specific root refusal.
        self.machines = {},
        self.refused("RED: root is only for machines of GitHub: minus", entries)
        # A self-hosted machine is refused before any list or root entry can authorize it.
        # This is a separate policy check, not a replacement for the root assertion above.
        self.machines = {"RUNNER_ENVIRONMENT": "self-hosted"},
        self.refused("RED: unisolated GitHub Actions and other CI are not supported, even without a list", entries)


if __name__ == "__main__":
    unittest.main()
