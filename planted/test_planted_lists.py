"""Which lists does planted.py refuse? Then it runs no test at all, and says for each list what is wrong."""
import json
import unittest
from pathlib import Path

from test_planted import LIST, MINUS, ONCE, PROTECTED, TIMES, Planted

REFUSED, NO_LIST = f"RED: {LIST} is not a valid list in HEAD", "no list of planted mistakes, because there is no .github/planted"


class TheLists(Planted):
    def refused(self, line, entries, files=()):
        with self.subTest(entries=str(entries)[-200:], files=files):
            self.expect(1, [line], entries, files=files)
            self.assertEqual(self.ran(), [])

    def test_an_entry_that_is_not_right(self):
        changes = [{"more": "x"}, {"root": "true"}, {"folder": 5}, {"name": 5}, {"ends_with": 5}, {"name": ONCE["name"]},
                   {"file": "/sums/add.py"}, {"file": "sums/../sums/add.py"}, {"folder": "/tmp"}, {"folder": ".."}, {"new": MINUS["old"]},
                   {"file": "sums/test_add.py"}, {"file": "add_test.py"}, {"file": "./tests/add.py"}, {"file": "a/Tests/Add.swift"},
                   {"file": f"./{LIST}"}]
        ends = "passed", "skipped", "no answer", "too long", "SystemExit", "KeyboardInterrupt", "GeneratorExit"
        changes += [{"ends_with": end} for end in ends]
        missing = {field: value for field, value in MINUS.items() if field != "old"}
        for wrong in "no object", missing, *(MINUS | change for change in changes):
            self.refused(f"{REFUSED}, entry 2", [ONCE, wrong, "no object"])  # the first one that is wrong
        for field, twice in ('"name": "minus"', '"name": "minus"'), ('"new": "one - two"', '"new": "0"'):
            self.refused(f"{REFUSED}, entry 2", json.dumps([ONCE, MINUS]).replace(field, f"{twice}, {field}"))

    def test_a_list_that_is_not_right(self):
        for text in "{ not json", "[" * 1_000_000, '{"a": 1}', "[]":
            self.refused(REFUSED, text)
        for name in ".github/planted/list.txt", ".github/planted/more/list.json", ".github/planted":
            self.refused(f"RED: {name} is not a valid list in HEAD", None, {name: [MINUS], PROTECTED: f'files = ["{name}"]'})

    def test_a_list_that_is_a_link_or_another_repository(self):
        """Nobody would protect the file behind it."""
        self.refused(REFUSED, Path("../../list.json"), {"list.json": [MINUS]})
        self.git("update-index", "--cacheinfo", f"160000,{'1' * 40},{LIST}")
        self.git("commit", "-q", "-m", "another repository")
        self.assertEqual(self.start(), (1, [REFUSED]))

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
        self.assertEqual(self.start(), (1, ["RED: git cannot read HEAD"]))  # there is no commit yet
        self.expect(0, [NO_LIST], None, files={PROTECTED: None})

    def test_a_workflow_on_a_machine_of_our_own(self):
        """There are no rooms, so nothing runs. Without a list there is nothing to run, and that is good."""
        self.machines = {"GITHUB_ACTIONS": "true"}, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "self-hosted"}
        self.refused("RED: this check only counts on a machine of GitHub, because only there each test has a room of its own", [MINUS])
        self.expect(0, [NO_LIST], None, files={PROTECTED: None})

    def test_root_on_another_machine(self):
        self.machines = {}, {"RUNNER_ENVIRONMENT": "self-hosted"}  # GitHub calls the second one, but it belongs to somebody
        self.refused("RED: root is only for machines of GitHub: minus", [ONCE, MINUS | {"root": True}, TIMES | {"root": True}])


if __name__ == "__main__":
    unittest.main()
