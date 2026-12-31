"""A whole run against a played gh, with a stop before and after each question, and with every answer that may be wrong."""
import hashlib
import json

from played import Played


class PublishTests(Played):
    def test_right_run(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.kinds(), self.expected_kinds())
        calls = self.log()
        patch = self.kinds().index("patch")
        self.assertTrue(all(not c["public"] for c in calls[:patch]))
        self.assertEqual(len(json.loads(self.state_path.read_text())["releases"]), 1)
        self.assert_good_final()
        self.assertEqual(r.stderr, "")
        last = r.stdout.strip().splitlines()[-1]
        tokens = [self.tag, self.sha] + [hashlib.sha256(self.files[n]).hexdigest() for n in sorted(self.files)]
        for token in tokens:
            self.assertIn(token, last)

    def test_stops_before_and_after_each_call(self):
        total = len(self.expected_kinds())
        for n in range(1, total + 1):
            for when in ("kill_before", "kill_after"):
                with self.subTest(call=n, when=when):
                    self.reset()
                    r = self.call(actions={str(n): {when: True}})
                    self.assertEqual(r.returncode, -9)
                    self.assert_no_bad_public()
                    r2 = self.call()
                    self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
                    self.assert_good_final()

    def test_tag_at_other_commit(self):
        self.reset()
        self.state["tags"][self.tag] = "b" * 40
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the tag stands at another commit", r.stdout + r.stderr)
        self.assertEqual(self.kinds(), ["match"])
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state["tags"], {self.tag: "b" * 40})
        self.assertEqual(state["releases"], [])

    def test_tag_at_right_commit_without_release(self):
        self.reset()
        self.state["tags"][self.tag] = self.sha
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertNotIn("create_tag", self.kinds())
        self.assert_good_final()

    def test_two_old_drafts_stay(self):
        self.reset()
        for rid in (1, 2):
            self.state["releases"].append({"id": rid, "tag_name": self.tag, "draft": True, "prerelease": True, "assets": []})
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("older drafts with this tag: 2", r.stderr)
        state = json.loads(self.state_path.read_text())
        drafts = [x for x in state["releases"] if x["tag_name"] == self.tag and x["draft"]]
        pubs = [x for x in state["releases"] if x["tag_name"] == self.tag and not x["draft"]]
        self.assertEqual([x["id"] for x in drafts], [1, 2])
        self.assertEqual(len(pubs), 1)
        self.assertEqual([a["name"] for a in pubs[0]["assets"]], sorted(self.files))

    def test_somebody_else_makes_tag(self):
        self.reset()
        create_tag_no = 5 + 2 * len(self.files) + 1
        r = self.call(actions={str(create_tag_no): {"side": "make_tag"}})
        self.assertEqual(r.returncode, 1)
        self.assert_no_bad_public()
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state["tags"].get(self.tag), self.sha)
        self.assertEqual(len(state["releases"]), 1)
        self.assertTrue(state["releases"][0]["draft"])

    def test_no_signature(self):
        self.reset()
        self.state["signed"] = None
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the file is not signed as what was built", r.stdout + r.stderr)
        self.assertEqual(self.kinds(), ["match", "list", "attest"])

    def test_other_predicate_kind_only(self):
        self.reset()
        self.state["signed"]["kind"] = "https://example.com/other"
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the list of packages is not the signed one", r.stdout + r.stderr)
        self.assertEqual(self.kinds(), ["match", "list", "attest", "attest_bom"])

    def test_predicate_differs_in_one_value(self):
        self.reset()
        pred = json.loads(self.files[self.list].decode())
        pred["a"] = 999
        self.state["signed"]["predicate"] = pred
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the list of packages is not the signed one", r.stdout + r.stderr)

    def test_predicate_key_order_is_right(self):
        self.files[self.list] = b'{"b":1,"a":2}'
        (self.folder / self.list).write_bytes(self.files[self.list])
        self.reset()
        self.state["signed"]["predicate"] = {"a": 2, "b": 1}
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assert_good_final()

    def test_asset_comes_back_with_other_bytes(self):
        self.reset()
        self.state["corrupt_get"] = ["a.txt"]
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("a.txt came back with other bytes", r.stdout + r.stderr)
        self.assert_no_bad_public()

    def test_asset_missing_at_last_look(self):
        self.reset()
        self.state["omit_final_assets"] = ["a.txt"]
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the release is not what was looked at", r.stdout + r.stderr)

    def test_longer_tag_is_not_ours(self):
        self.reset()
        self.state["tags"] = {self.tag + "-x": "b" * 40}
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state["tags"].get(self.tag), self.sha)
        self.assertFalse(state["releases"][0]["draft"])

    def test_public_release_on_second_page(self):
        self.reset()
        self.make_public()
        there = self.state["releases"][0]["id"]
        self.state["release_pages"] = [[], [{"id": there, "tag_name": self.tag, "draft": False, "prerelease": True}]]
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.kinds(), ["match", "list", "attest", "attest_bom", "final_release", "final_ref"])
        self.assert_good_final()

    def test_signature_calls_have_all_words(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        identity = f"https://github.com/{self.repo}/.github/workflows/release.yml@refs/heads/main"
        for c in self.log():
            if c["args"][0] != "attestation":
                continue
            a = c["args"]
            for flag, val in [
                ("--repo", self.repo), ("--cert-identity", identity),
                ("--source-ref", "refs/heads/main"), ("--source-digest", self.sha),
            ]:
                self.assertIn(flag, a)
                self.assertEqual(a[a.index(flag) + 1], val)
            self.assertNotIn("--signer-workflow", a)  # gh does not take both
            self.assertIn("--deny-self-hosted-runners", a)
            self.assertIn("--format", a)
            self.assertEqual(a[a.index("--format") + 1], "json")
            if "--predicate-type" in a:
                self.assertEqual(a[a.index("--predicate-type") + 1], "https://cyclonedx.org/bom")

    def test_signature_exit1_with_good_list(self):
        n = self.expected_kinds().index("attest") + 1
        r = self.call(actions={str(n): {"attest_exit1_good": True}})
        self.assertEqual(r.returncode, 1)
        self.assertIn("the file is not signed as what was built", r.stdout + r.stderr)
        self.assert_no_bad_public()

    def test_signature_empty_list(self):
        n = self.expected_kinds().index("attest") + 1
        r = self.call(actions={str(n): {"attest_empty_list": True}})
        self.assertEqual(r.returncode, 1)
        self.assertIn("the file is not signed as what was built", r.stdout + r.stderr)
        self.assert_no_bad_public()

    def test_final_look_wrong(self):
        fr = self.expected_kinds().index("final_release") + 1
        fref = self.expected_kinds().index("final_ref") + 1
        cases = [
            ("id", {str(fr): {"final_id": 999}}),
            ("draft", {str(fr): {"final_draft": True}}),
            ("prerelease", {str(fr): {"final_prerelease": False}}),
            ("commit", {str(fref): {"final_sha": "b" * 40}}),
        ]
        for name, actions in cases:
            with self.subTest(case=name):
                self.reset()
                r = self.call(actions=actions)
                self.assertEqual(r.returncode, 1)
                self.assertIn("the release is not what was looked at", r.stdout + r.stderr)
                self.assert_no_bad_public()

    def test_patch_body_is_exact(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        i = self.kinds().index("patch")
        body = json.loads(self.log()[i]["stdin"])
        self.assertEqual(body, {
            "tag_name": self.tag,
            "target_commitish": self.sha,
            "name": self.tag,
            "body": "Built from commit " + self.sha + ".",
            "draft": False,
            "prerelease": True,
            "make_latest": "false",
        })

    def test_upload_answer_wrong_name_or_size(self):
        up = self.expected_kinds().index("upload") + 1
        cases = [("upload_name", "wrong.txt"), ("upload_size", 999), ("upload_size", True), ("upload_size", 1.0)]
        for field, val in cases:
            with self.subTest(field=field, val=val):
                self.reset()
                r = self.call(actions={str(up): {field: val}})
                self.assertEqual(r.returncode, 1)
                self.assertIn("a.txt arrived with another name or size", r.stdout + r.stderr)
                self.assert_no_bad_public()

    def test_id_not_a_number(self):
        kinds = self.expected_kinds()
        for kind, field in (("create_draft", "draft_id"), ("upload", "upload_id")):
            asked = kinds[:kinds.index(kind) + 1]
            for val in ("x", None, True, 1.0, 0, -1):
                with self.subTest(field=field, val=val):
                    self.reset()
                    r = self.call(actions={str(len(asked)): {field: val}})
                    self.assertEqual(r.returncode, 1)
                    self.assertEqual(r.stderr, "the command could not be finished\n")
                    self.assertEqual(self.kinds(), asked)
                    self.assert_no_bad_public()

    def test_draft_wrong_before_public(self):
        cases = [
            ("id", {"id": 999}),
            ("draft", {"draft": False}),
            ("prerelease", {"prerelease": False}),
            ("tag", {"tag_name": "other-tag"}),
            ("commit", {"target_commitish": "b" * 40}),
            ("name", {"name": "other"}),
            ("text", {"body": "other"}),
            ("too_much", {"assets": "more"}),
            ("too_few", {"assets": "fewer"}),
            ("asset_id", {"assets": [{"id": 999}]}),
            ("asset_name", {"assets": [{"name": "other.txt"}]}),
            ("asset_size", {"assets": [{"size": 999}]}),
            ("asset_digest", {"assets": [{"digest": "sha256:" + "0" * 64}]}),
            ("asset_state", {"assets": [{"state": "starter"}]}),
            ("asset_digest_null", {"assets": [{"digest": None}]}),
        ]
        for name, over in cases:
            with self.subTest(case=name):
                self.assert_draft_wrong(over)

    def test_final_look_wrong_digest(self):
        self.reset()
        self.state["final_over"] = {"assets": [{"digest": "sha256:" + "0" * 64}]}
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the release is not what was looked at", r.stdout + r.stderr)
        self.assertEqual(self.kinds(), self.expected_kinds()[:-1] + ["take_back", "look_draft"])

    def test_lost_answer(self):
        four = ["match", "list", "attest", "attest_bom", "final_release", "final_ref"]
        for kind in ("create_tag", "patch"):
            with self.subTest(kind=kind):
                self.reset()
                n = self.expected_kinds().index(kind) + 1
                r = self.call(actions={str(n): {"fail_after": True}})
                self.assertEqual(r.returncode, 1)
                self.assert_no_bad_public()
                self.log_path.unlink()
                r2 = self.call()
                self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
                state = json.loads(self.state_path.read_text())
                pubs = [x for x in state["releases"] if x["tag_name"] == self.tag and not x["draft"]]
                self.assertEqual(len(pubs), 1)
                self.assertEqual([a["name"] for a in pubs[0]["assets"]], sorted(self.files))
                self.assertEqual(state["tags"], {self.tag: self.sha})
                if kind == "patch":
                    self.assertEqual(self.kinds(), four)

    def test_another_release_public_already(self):
        three = ["match", "list", "attest", "attest_bom", "final_release"]
        four = three + ["final_ref"]
        cases = [
            ("digest", {"final_over": {"assets": [{"digest": "sha256:" + "0" * 64}]}}, {}, three),
            ("size", {"final_over": {"assets": [{"size": 999}]}}, {}, three),
            ("name", {"final_over": {"assets": [{"name": "other.txt"}]}}, {}, three),
            ("too_much", {"final_over": {"assets": "more"}}, {}, three),
            ("too_few", {"final_over": {"assets": "fewer"}}, {}, three),
            ("no_prerelease", {"final_over": {"prerelease": False}}, {}, three),
            ("another_id", {"final_over": {"id": 77}}, {}, three),
            ("tag_moved_since", {}, {"6": {"final_sha": "b" * 40}}, four),
        ]
        for name, change, actions, asked in cases:
            with self.subTest(case=name):
                self.reset()
                self.make_public()
                self.state.update(change)
                self.assert_nothing_changes(actions, asked, "another release is public already, nothing is changed")

    def test_public_release_at_another_commit(self):
        self.make_public()
        self.state["tags"][self.tag] = "b" * 40
        self.assert_nothing_changes({}, ["match"], "the tag stands at another commit")

    def test_draft_deleted_after_last_upload(self):
        self.reset()
        self.state["vanish_after"] = sorted(self.files)[-1]
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("patch", self.kinds())
        self.assert_no_bad_public()
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state["releases"], [])

    def test_input_too_big(self):
        big = 200 * 1024 * 1024
        cases = [("one", [("big.bin", big + 1)]), ("all", [("b%d.bin" % i, big) for i in range(3)])]
        for name, bigs in cases:
            with self.subTest(case=name):
                self.reset()
                folder = self.root / name
                folder.mkdir()
                for fname, data in self.files.items():
                    (folder / fname).write_bytes(data)
                for fname, size in bigs:
                    with open(folder / fname, "wb") as f:
                        f.truncate(size)
                r = self.call(folder=folder)
                self.assertEqual(r.returncode, 1)
                self.assertIn("the input is not right", r.stdout + r.stderr)
                self.assertEqual(self.log(), [])

    def test_no_input_calls_have_empty_stdin(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        for c in self.log():
            if "--input" not in c["args"]:
                self.assertEqual(c["stdin"], "")
