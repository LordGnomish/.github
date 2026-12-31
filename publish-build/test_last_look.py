"""The last look: each word of what is public, the tag as a whole, the way back, and the files while they are open."""
import json
import os
from unittest import mock

import publish
from played import Played

FINAL = "the release is not what was looked at"
DRAFT_AGAIN = FINAL + ", it is a draft again"
STILL_PUBLIC = FINAL + ", and it is still public"
NOBODY_KNOWS = FINAL + ", and nobody knows whether it is still public"
WAY_BACK = ["take_back", "look_draft"]
FOUR = ["match", "list", "attest", "attest_bom"]
OTHER_NUMBER = {"assets": [{"id": 99}]}
OUR_TAG_WRONG = [{"sha": "b" * 40}, {"type": "tag"}, {"object": None}]
NOT_OUR_TAG = [{"ref": "refs/tags/other"}, ["no tag"]]


def wrong_releases():
    """Each word of it once as another one, one file more, one file fewer, and something that is no release at all."""
    words = [{"id": 99}, {"id": True}, {"id": 1.0}, {"tag_name": "build-x"}, {"target_commitish": "b" * 40}]
    words += [{"name": "other"}, {"name": None}, {"without": "name"}]
    words += [{"body": "other"}, {"body": None}, {"without": "body"}]
    words += [{"draft": True}, {"draft": None}, {"draft": 0}]
    words += [{"prerelease": False}, {"prerelease": None}, {"prerelease": 1}]
    fields = [("name", "b.txt"), ("size", 4), ("state", "new"), ("digest", "sha256:" + "0" * 64), ("digest", None)]
    fields += [("size", True), ("size", 1.0), ("id", True), ("id", 1.0), ("id", 0), ("id", -1), ("id", None)]
    fields += [("id", 2), ("name", "bom.json")]  # what the second file has
    words += [{"assets": [{field: value}]} for field, value in fields]
    words += [{"assets": "more"}, {"assets": "twice"}, {"assets": "fewer"}]
    return words + [{"without": "assets"}, {"rows": [None] * 3}, ["no release"]]


def large(path):
    """A file that is larger than any memory, with nothing on the disk. One can look at it, but not read it."""
    path.touch()
    os.truncate(path, 1 << 40)


class LastLook(Played):
    def ends_with(self, sentence, asked, actions=None, **words):
        """A whole run with these words in the state: what it says and what it asks. Is its release a draft then?"""
        self.reset()
        self.state.update(words)
        self.save_state()
        result = self.call(actions=actions)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.splitlines()[-1], sentence)
        self.assertEqual(self.kinds(), asked)
        [release] = json.loads(self.state_path.read_text())["releases"]
        return release["draft"]

    def read_while(self, change):
        """What the program reads out of a.txt when somebody changes this file right after it was looked at."""
        look = os.fstat
        path = self.folder / "a.txt"

        def played(descriptor):
            seen = look(descriptor)
            if os.path.samestat(seen, path.stat()):
                change(path)
            return seen

        with mock.patch("os.fstat", played):
            return publish.read_folder(str(self.folder), self.main, self.list)[1]["a.txt"]

    def test_each_word_of_the_last_answer_counts(self):
        asked = self.expected_kinds()[:-1] + WAY_BACK
        for over in [*wrong_releases(), OTHER_NUMBER]:
            with self.subTest(over=over):
                self.assertTrue(self.ends_with(DRAFT_AGAIN, asked, final_over=over))

    def test_release_public_before_the_run(self):
        self.make_public()
        public = self.state
        cases = [("final_over", over, ["final_release"]) for over in wrong_releases()]
        cases += [("ref_over", over, ["final_release", "final_ref"]) for over in OUR_TAG_WRONG + NOT_OUR_TAG]
        for word, over, asked in cases:
            with self.subTest(word=word, over=over):
                self.log_path.unlink(missing_ok=True)
                self.state = public | {word: over}
                self.assert_nothing_changes(None, FOUR + asked, "another release is public already, nothing is changed")

    def test_release_public_before_the_run_other_file_id_is_fine(self):
        self.make_public()
        self.state["final_over"] = OTHER_NUMBER
        self.save_state()
        before = self.state_path.read_text()
        result = self.call()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.kinds(), [*FOUR, "final_release", "final_ref"])
        self.assertEqual(self.state_path.read_text(), before)

    def test_release_public_before_the_run_without_a_number(self):
        self.make_public()
        public = self.state
        for number in (None, "1", True, 1.0, 0, -1):
            for draft in (False, True):
                with self.subTest(number=number, draft=draft):
                    self.log_path.unlink(missing_ok=True)
                    listed = [[{"id": number, "tag_name": self.tag, "draft": draft}]]
                    self.state = public | {"release_pages": listed, "final_over": {"id": number}}
                    self.assert_nothing_changes(None, FOUR[:2], "the command could not be finished")

    def test_tag_at_the_beginning(self):
        for over in OUR_TAG_WRONG:
            with self.subTest(over=over):
                self.reset()
                self.state["tags"] = {self.tag: self.sha}
                self.state["match_over"] = over
                self.assert_nothing_changes(None, ["match"], "the tag stands at another commit")

    def test_tag_ref_at_the_beginning_does_not_count(self):
        asked = self.expected_kinds()[:-4]
        for over in NOT_OUR_TAG:
            with self.subTest(over=over):
                words = {"tags": {self.tag: self.sha}, "match_over": over}
                self.assertTrue(self.ends_with("the command could not be finished", asked, **words))

    def test_tag_at_its_making(self):
        asked = self.expected_kinds()[:-4]
        for over in OUR_TAG_WRONG + NOT_OUR_TAG:
            with self.subTest(over=over):
                self.assertTrue(self.ends_with("the command could not be finished", asked, make_over=over))

    def test_tag_at_the_end(self):
        asked = self.expected_kinds() + WAY_BACK
        for over in OUR_TAG_WRONG + NOT_OUR_TAG:
            with self.subTest(over=over):
                self.assertTrue(self.ends_with(DRAFT_AGAIN, asked, ref_over=over))

    def test_way_back_is_believed_only_when_it_was_seen(self):
        asked = self.expected_kinds()[:-2] + WAY_BACK
        back, look = str(len(asked) - 1), str(len(asked))
        cases = [
            ("yes, and it is a draft", {}, {}, DRAFT_AGAIN, True),
            ("yes, and it is still public", {"take_back_lied": True}, {}, STILL_PUBLIC, False),
            ("no, and it is a draft all the same", {}, {back: {"fail_after": True}}, DRAFT_AGAIN, True),
            ("no, and it is still public", {}, {back: {"fail": True}}, STILL_PUBLIC, False),
            ("no answer to the last question", {}, {look: {"fail": True}}, NOBODY_KNOWS, True),
            ("another number", {"draft_over_last": {"id": 999}}, {}, NOBODY_KNOWS, True),
            ("true in place of the number 1", {"draft_over_last": {"id": True}}, {}, NOBODY_KNOWS, True),
            ("1.0 in place of the number 1", {"draft_over_last": {"id": 1.0}}, {}, NOBODY_KNOWS, True),
            ("another number that is public", {"draft_over_last": {"id": 999, "draft": False}}, {}, NOBODY_KNOWS, True),
            ("neither of both", {"draft_over_last": {"draft": None}}, {}, NOBODY_KNOWS, True),
            ("a word in place of true", {"draft_over_last": {"draft": "true"}}, {}, NOBODY_KNOWS, True),
            ("no release at all", {"draft_over_last": ["no release"]}, {}, NOBODY_KNOWS, True),
        ]
        for name, text in (("no JSON", "<html>"), ("nothing", ""), ("nested too deep", "[" * 100_000)):
            cases.append((f"{name}, but it is a draft", {}, {back: {"says": text}}, DRAFT_AGAIN, True))
            cases.append((f"{name} at the last question", {}, {look: {"says": text}}, NOBODY_KNOWS, True))
        address = f"repos/{self.repo}/releases/1"
        for name, words, actions, sentence, draft in cases:
            with self.subTest(case=name):
                self.assertEqual(self.ends_with(sentence, asked, actions, patch_over={"id": 99}, **words), draft)
                last = [call["args"] for call in self.log()[-2:]]
                self.assertEqual(last, [["api", "-X", "PATCH", address, "--input", "-"], ["api", address]])

    def test_bad_input_asks_nothing(self):
        cases = {
            "link": lambda path: path.symlink_to("a.txt"),
            "folder": lambda path: path.mkdir(),
            "pipe": os.mkfifo,
            "large": large,
        }
        for name, make in cases.items():
            with self.subTest(case=name):
                path = self.folder / name
                make(path)
                self.assert_nothing_changes(None, [], "the input is not right")
                path.rmdir() if name == "folder" else path.unlink()

    def test_size_between_look_and_read(self):
        cases = {"longer": lambda path: path.write_bytes(b"alphas"), "shorter": lambda path: path.write_bytes(b"alph")}
        for name, change in cases.items():
            with self.subTest(case=name):
                (self.folder / "a.txt").write_bytes(b"alpha")
                with self.assertRaises(publish.Halt) as caught:
                    self.read_while(change)
                self.assertEqual(str(caught.exception), "the input is not right")

    def test_a_file_is_opened_once(self):
        (self.folder / "a.txt").write_bytes(b"alpha")
        other = self.root / "other"
        other.write_bytes(b"omega")
        self.assertEqual(self.read_while(other.replace), b"alpha")
        self.assertEqual((self.folder / "a.txt").read_bytes(), b"omega")
