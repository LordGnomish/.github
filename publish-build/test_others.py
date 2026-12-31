import hashlib
import json
from played import Played


class Others(Played):
    def call(self, *args, **kwargs):
        r = super().call(*args, **kwargs)
        for c in self.log():
            self.assertNotIn("DELETE", " ".join(c["args"]))
        return r

    def now(self):
        return json.loads(self.state_path.read_text())

    def subj(self, names):
        return [{"name": n, "digest": {"sha256": hashlib.sha256(self.files[n]).hexdigest()}} for n in names]

    def bom(self):
        return [{"name": self.main, "digest": {"sha256": hashlib.sha256(self.files[self.main]).hexdigest()}}]

    def test_signed_subject_wrong(self):
        names = sorted(self.files)
        good = self.subj(names)
        wrong_digest = [dict(e) for e in good]
        wrong_digest[0]["digest"] = {"sha256": "0" * 64}
        wrong_name = [dict(e) for e in good]
        wrong_name[0]["name"] = "other.txt"
        cases = [
            ("missing", self.subj(names[:-1])),
            ("more", good + [{"name": "extra.txt", "digest": {"sha256": "0" * 64}}]),
            ("digest", wrong_digest),
            ("name", wrong_name),
            ("twice", good + [good[0]]),
        ]
        for name, subject in cases:
            with self.subTest(case=name):
                self.reset()
                self.state["signed"]["subject"] = subject
                self.save_state()
                r = self.call()
                self.assertEqual(r.returncode, 1)
                self.assertIn("the file is not signed as what was built", r.stdout + r.stderr)
                self.assertEqual(self.kinds(), ["match", "list", "attest"])
                self.assertEqual(self.now()["releases"], [])

    def test_bom_subject_wrong(self):
        cases = [
            ("digest", [{"name": self.main, "digest": {"sha256": "0" * 64}}]),
            ("file", self.subj(["a.txt"])),
            ("two", self.subj(sorted(self.files)[:2])),
        ]
        for name, bom in cases:
            with self.subTest(case=name):
                self.reset()
                self.state["signed"]["bom_subject"] = bom
                self.save_state()
                r = self.call()
                self.assertEqual(r.returncode, 1)
                self.assertIn("the list of packages is not the signed one", r.stdout + r.stderr)
                self.assertEqual(self.kinds(), ["match", "list", "attest", "attest_bom"])

    def test_right_entry_comes_second(self):
        self.reset()
        kind = self.state["signed"]["kind"]
        self.state["signed"]["more"] = [
            {},
            None,
            {"predicate": {"x": 1}, "predicateType": kind},
            {"predicate": self.state["signed"]["predicate"], "predicateType": kind,
             "subject": [{"name": "other.txt", "digest": {"sha256": "0" * 64}}]},
        ]
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assert_good_final()

    def test_two_halves_are_not_one_whole(self):
        self.reset()
        kind = self.state["signed"]["kind"]
        self.state["signed"]["bom_subject"] = [{"name": "other.txt", "digest": {"sha256": "0" * 64}}]
        self.state["signed"]["more"] = [{"predicate": {"wrong": True}, "predicateType": kind, "subject": self.bom()}]
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the list of packages is not the signed one", r.stdout + r.stderr)
        self.assertEqual(self.kinds(), ["match", "list", "attest", "attest_bom"])

    def test_public_already_and_not_signed(self):
        self.make_public()
        self.state["signed"]["subject"] = []
        self.save_state()
        before = self.state_path.read_text()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the file is not signed as what was built", r.stdout + r.stderr)
        self.assertEqual(self.kinds(), ["match", "list", "attest"])
        self.assertEqual(self.state_path.read_text(), before)

    def test_swap_goes_back_to_draft(self):
        self.reset()
        self.state["swap"] = "a.txt"
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the release is not what was looked at, it is a draft again", r.stdout + r.stderr)
        self.assertEqual(self.kinds()[-2:], ["take_back", "look_draft"])
        self.assert_no_bad_public()

    def test_swap_and_way_back_fails(self):
        self.reset()
        self.state["swap"] = "a.txt"
        self.save_state()
        n = self.expected_kinds().index("patch") + 2
        r = self.call(actions={str(n): {"fail": True}})
        self.assertEqual(r.returncode, 1)
        self.assertIn("the release is not what was looked at, and it is still public", r.stdout + r.stderr)
        self.assertEqual(self.kinds().count("take_back"), 1)

    def test_each_word_of_the_answer_counts(self):
        wrong = [{"id": 99}, {"tag_name": "build-x"}, {"target_commitish": "b" * 40}, {"name": "other"}]
        wrong += [{"body": "other"}, {"draft": True}, {"draft": None}, {"prerelease": False}, {"prerelease": None}]
        fields = [("id", 99), ("name", "b.txt"), ("size", 4), ("state", "new")]
        fields += [("digest", "sha256:" + "0" * 64), ("digest", None)]
        wrong += [{"assets": [{key: value}]} for key, value in fields]
        for over in wrong:
            with self.subTest(over=over):
                self.reset()
                self.state["patch_over"] = over
                self.save_state()
                r = self.call()
                self.assertEqual(r.returncode, 1)
                self.assertIn("the release is not what was looked at, it is a draft again", r.stdout + r.stderr)
                self.assertEqual(self.kinds(), self.expected_kinds()[:-2] + ["take_back", "look_draft"])
                self.assertTrue(all(release["draft"] for release in self.now()["releases"]))

    def test_draft_words_changed_before_patch(self):
        self.reset()
        n = self.expected_kinds().index("patch") + 1
        r = self.call(actions={str(n): {"side": "change_draft"}})
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assert_good_final()
        self.assertEqual(self.kinds(), self.expected_kinds())

    def test_answer_after_change_lost(self):
        for kind in ("patch", "final_release", "final_ref"):
            with self.subTest(kind=kind):
                self.reset()
                n = self.expected_kinds().index(kind) + 1
                r = self.call(actions={str(n): {"fail_after": True}})
                self.assertEqual(r.returncode, 1)
                self.assertIn("the command could not be finished", r.stdout + r.stderr)
                self.assertNotIn("take_back", self.kinds())
                self.log_path.unlink()
                r2 = self.call()
                self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)

    def test_other_run_was_quicker(self):
        self.reset()
        n = self.expected_kinds().index("patch") + 1
        r = self.call(actions={str(n): {"side": "other_public"}})
        self.assertEqual(r.returncode, 1)
        self.assertIn("the command could not be finished", r.stdout + r.stderr)
        self.assertNotIn("take_back", self.kinds())
        state = self.now()
        pubs = [x for x in state["releases"] if x["tag_name"] == self.tag and not x["draft"]]
        drafts = [x for x in state["releases"] if x["tag_name"] == self.tag and x["draft"]]
        self.assertEqual(len(pubs), 1)
        self.assertEqual([a["name"] for a in pubs[0]["assets"]], sorted(self.files))
        self.assertEqual(len(drafts), 1)
        self.log_path.unlink()
        r2 = self.call()
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)

    def test_uploads_send_bytes(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for c in self.log():
            a = c["args"]
            if not any(x.startswith("https://uploads.github.com/") for x in a):
                continue
            url = next(x for x in a if x.startswith("https://uploads.github.com/"))
            name = url.split("name=")[1]
            self.assertIn("-H", a)
            self.assertIn("Content-Type:application/octet-stream", a)
            self.assertIn("Content-Length:" + str(len(self.files[name])), a)
            self.assertEqual(a[a.index("--input") + 1], "-")
            self.assertEqual(c["stdin"], self.files[name].decode("utf-8", "replace"))
