"""A whole run against a played gh, with a stop before and after each question, and with every answer that may be wrong."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

FAKE_GH = r'''#!/usr/bin/env python3
import base64
import hashlib
import json
import os
import signal
import sys

STATE = os.environ["PUBLISH_TEST_STATE"]
LOG = os.environ["PUBLISH_TEST_LOG"]
ACTIONS = json.loads(os.environ.get("PUBLISH_TEST_ACTIONS", "{}"))
TAG = "build-" + os.environ.get("GITHUB_SHA", "")

def load():
    with open(STATE, "r", encoding="utf-8") as f:
        return json.load(f)

def save(s):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f)
    os.replace(tmp, STATE)

def count():
    if not os.path.exists(LOG):
        return 0
    with open(LOG, "r", encoding="utf-8") as f:
        return sum(1 for _ in f)

def public(s):
    return any(r.get("tag_name") == TAG and not r.get("draft") for r in s.get("releases", []))

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

s = load()
n = count() + 1
act = ACTIONS.get(str(n), {})
if act.get("kill_before"):
    os.kill(os.getppid(), signal.SIGKILL)
    sys.exit(1)

args = sys.argv[1:]
stdin = sys.stdin.buffer.read()
if "--input" in args:
    source = args[args.index("--input") + 1]
    if source != "-":
        with open(source, "rb") as given:
            stdin = given.read()

if act.get("side") == "make_tag":
    s.setdefault("tags", {})[TAG] = os.environ.get("GITHUB_SHA", "")
    save(s)

code = 0
text = ""
payload = None
is_bytes = False

def find_release(rid):
    for r in s.get("releases", []):
        if r["id"] == rid:
            return r
    return None

def find_asset(aid):
    for r in s.get("releases", []):
        for a in r["assets"]:
            if a["id"] == aid:
                return r, a
    return None, None

def asset_row(a):
    d = a.get("digest")
    if d is None and "content" in a:
        d = "sha256:" + hashlib.sha256(base64.b64decode(a["content"])).hexdigest()
    return {"id": a["id"], "name": a["name"], "size": a["size"], "state": a.get("state", "uploaded"), "digest": d}

def over_ans(ans, over):
    over = dict(over or {})
    want = over.pop("assets", None)
    rows = ans["assets"]
    if want == "more":
        rows = rows + [{"id": 999, "name": "x.bin", "size": 1, "state": "uploaded", "digest": "sha256:x"}]
    elif want == "fewer":
        rows = rows[:-1]
    elif want:
        rows = [dict(r, **o) for r, o in zip(rows, want)] + rows[len(want):]
    ans.update(over)
    ans["assets"] = rows
    return ans

if act.get("fail"):
    code = 1
    text = act.get("stderr", "fake failure")
elif args[0] == "attestation":
    path = args[2]
    ptype = args[args.index("--predicate-type") + 1] if "--predicate-type" in args else None
    signed = s.get("signed")
    if act.get("attest_empty_list"):
        payload = "[]"
    elif act.get("attest_exit1_good"):
        payload = json.dumps([{"verificationResult": {"statement": {"predicate": (signed or {}).get("predicate"), "predicateType": (signed or {}).get("kind")}}}])
        code = 1
        text = "exit 1 with good stdout"
    elif not signed or signed.get("path") != path or sha256_file(path) != signed.get("sha256"):
        code = 1
        text = "not signed"
    elif ptype is None:
        payload = json.dumps([{"verificationResult": {"statement": {"predicate": signed.get("predicate"), "predicateType": signed.get("kind")}}}])
    elif signed.get("kind") != ptype:
        code = 1
        text = "wrong predicate kind"
    else:
        payload = json.dumps([{"verificationResult": {"statement": {"predicate": signed.get("predicate"), "predicateType": ptype}}}])
elif args[0] == "api":
    rest = args[1:]
    joined = " ".join(rest)
    if "matching-refs/tags/" in joined:
        entries = [{"ref": "refs/tags/" + t, "object": {"sha": sh}} for t, sh in s.get("tags", {}).items()]
        payload = json.dumps(entries)
    elif "--paginate" in rest and "/releases?per_page=100" in joined:
        rows = [{"id": r["id"], "tag_name": r["tag_name"], "draft": r["draft"], "prerelease": r.get("prerelease", False)} for r in s.get("releases", [])]
        payload = json.dumps(s.get("release_pages") or [rows])
    elif rest[0] == "-X" and rest[1] == "DELETE" and "/releases/" in rest[2]:
        rid = int(rest[2].rsplit("/", 1)[1])
        s["releases"] = [r for r in s.get("releases", []) if r["id"] != rid]
        payload = "{}"
    elif rest[0] == "-X" and rest[1] == "POST" and rest[2].startswith("repos/") and rest[2].endswith("/releases"):
        body = json.loads(stdin.decode("utf-8") or "{}")
        rid = max([r["id"] for r in s.get("releases", [])], default=0) + 1
        rel = {"id": rid, "tag_name": body["tag_name"], "target_commitish": body["target_commitish"], "name": body["name"], "body": body["body"], "draft": body["draft"], "prerelease": body["prerelease"], "assets": []}
        s.setdefault("releases", []).append(rel)
        payload = json.dumps({"id": act.get("draft_id", rid)})
    elif rest[0] == "-X" and rest[1] == "POST" and rest[2].startswith("https://uploads.github.com/"):
        url = rest[2]
        rid = int(url.split("/releases/")[1].split("/")[0])
        name = url.split("name=")[1]
        rel = find_release(rid)
        aid = max([a["id"] for r in s.get("releases", []) for a in r["assets"]], default=0) + 1
        rel["assets"].append({"id": aid, "name": name, "size": len(stdin), "content": base64.b64encode(stdin).decode("ascii")})
        if s.get("vanish_after") == name:
            s["releases"] = [r for r in s["releases"] if r["id"] != rid]
        payload = json.dumps({"id": act.get("upload_id", aid), "name": act.get("upload_name", name), "size": act.get("upload_size", len(stdin))})
    elif rest[0].startswith("repos/") and "/releases/assets/" in rest[0]:
        aid = int(rest[0].rsplit("/", 1)[1])
        rel, asset = find_asset(aid)
        if asset is None:
            code = 1
            text = "asset not found"
        else:
            data = base64.b64decode(asset["content"])
            if asset["name"] in s.get("corrupt_get", []):
                data = bytes([data[0] ^ 1]) + data[1:] if data else b"x"
            payload = data
            is_bytes = True
    elif rest[0] == "-X" and rest[1] == "POST" and "/git/refs" in rest[2]:
        body = json.loads(stdin.decode("utf-8") or "{}")
        ref = body["ref"]
        tag = ref.split("/")[-1]
        if tag in s.get("tags", {}):
            code = 1
            text = "ref already exists"
        else:
            s.setdefault("tags", {})[tag] = body["sha"]
            payload = json.dumps({"ref": ref, "object": {"sha": body["sha"]}})
    elif rest[0] == "-X" and rest[1] == "PATCH" and "/releases/" in rest[2]:
        rid = int(rest[2].rsplit("/", 1)[1])
        body = json.loads(stdin.decode("utf-8") or "{}")
        rel = find_release(rid)
        rel["draft"] = body["draft"]
        rel["prerelease"] = body["prerelease"]
        rel["make_latest"] = body.get("make_latest")
        payload = json.dumps({"id": rid, "draft": False, "prerelease": True})
    elif rest[0].startswith("repos/") and "/releases/tags/" in rest[0]:
        tag = rest[0].rsplit("/", 1)[1]
        rel = next((r for r in s.get("releases", []) if r["tag_name"] == tag), None)
        omit = s.get("omit_final_assets", [])
        rows = [asset_row(a) for a in rel.get("assets", []) if a["name"] not in omit]
        ans = {"id": act.get("final_id", rel["id"]), "tag_name": rel["tag_name"]}
        ans["draft"] = act.get("final_draft", rel["draft"])
        ans["prerelease"] = act.get("final_prerelease", rel["prerelease"])
        ans["target_commitish"] = rel.get("target_commitish")
        ans["assets"] = rows
        payload = json.dumps(over_ans(ans, s.get("final_over", {})))
    elif rest[0].startswith("repos/") and "/releases/" in rest[0]:
        rid = int(rest[0].rsplit("/", 1)[1])
        rel = find_release(rid) or {"id": 0, "draft": False, "prerelease": False, "tag_name": "", "assets": []}
        ans = {"id": rel["id"], "draft": rel["draft"], "prerelease": rel["prerelease"]}
        ans["tag_name"] = rel["tag_name"]
        ans["target_commitish"] = rel.get("target_commitish")
        ans["assets"] = [asset_row(a) for a in rel.get("assets", [])]
        payload = json.dumps(over_ans(ans, s.get("draft_over", {})))
    elif rest[0].startswith("repos/") and "/git/ref/tags/" in rest[0]:
        tag = rest[0].rsplit("/", 1)[1]
        if tag in s.get("tags", {}):
            payload = json.dumps({"object": {"sha": act.get("final_sha", s["tags"][tag])}})
        else:
            code = 1
            text = "ref not found"
    else:
        code = 2
        text = "unknown api call: " + joined
else:
    code = 2
    text = "unknown call"

if act.get("fail_after"):
    code = 1
    text = act.get("stderr", "fake failure")

save(s)
with open(LOG, "a", encoding="utf-8") as f:
    f.write(json.dumps({"n": n, "args": args, "stdin": stdin.decode("utf-8", "replace"), "code": code, "public": public(s)}) + "\n")
if act.get("kill_after"):
    os.kill(os.getppid(), signal.SIGKILL)
    sys.exit(1)
if code != 0:
    if act.get("attest_exit1_good") and payload is not None and not is_bytes:
        sys.stdout.write(payload)
    sys.stderr.write(text + "\n")
    sys.exit(code)
if is_bytes:
    sys.stdout.buffer.write(payload)
else:
    sys.stdout.write(payload or "")
'''


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state_path = self.root / "state.json"
        self.log_path = self.root / "calls.jsonl"
        gh = self.bin / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.folder = self.root / "files"
        self.folder.mkdir()
        self.sha = "a" * 40
        self.tag = "build-" + self.sha
        self.repo = "owner/name"
        self.files = {"a.txt": b"alpha", "bom.json": b'{"a":2,"b":1}', "main.bin": b"main"}
        self.main = "main.bin"
        self.list = "bom.json"
        for name, data in self.files.items():
            (self.folder / name).write_bytes(data)
        self.reset()

    def tearDown(self):
        self.tmp.cleanup()

    def reset(self):
        self.state = {
            "tags": {},
            "releases": [],
            "signed": {
                "path": str(self.folder / self.main),
                "sha256": hashlib.sha256(self.files[self.main]).hexdigest(),
                "predicate": json.loads(self.files[self.list].decode()),
                "kind": "https://cyclonedx.org/bom",
            },
            "corrupt_get": [],
            "omit_final_assets": [],
        }
        self.save_state()
        if self.log_path.exists():
            self.log_path.unlink()

    def save_state(self):
        self.state_path.write_text(json.dumps(self.state))

    def log(self):
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text().splitlines()]

    def call(self, actions=None, env_extra=None, folder=None, main=None, lst=None):
        env = os.environ.copy()
        env["GITHUB_REPOSITORY"] = self.repo
        env["GITHUB_SHA"] = self.sha
        env["GITHUB_WORKFLOW_REF"] = f"{self.repo}/.github/workflows/release.yml@refs/heads/main"
        env["PUBLISH_FOLDER"] = str(folder or self.folder)
        env["PUBLISH_MAIN"] = main or self.main
        env["PUBLISH_LIST"] = lst or self.list
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["PUBLISH_TEST_STATE"] = str(self.state_path)
        env["PUBLISH_TEST_LOG"] = str(self.log_path)
        env["PUBLISH_TEST_ACTIONS"] = json.dumps(actions or {})
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-I", "publish.py"], cwd=HERE, env=env, capture_output=True, text=True, timeout=30,
            stdin=subprocess.DEVNULL, check=False,
        )

    def kinds(self):
        out = []
        for c in self.log():
            a = c["args"]
            if a[0] == "attestation":
                out.append("attest_bom" if "--predicate-type" in a else "attest")
                continue
            s = " ".join(a)
            if "matching-refs" in s:
                out.append("match")
            elif "per_page=100" in s:
                out.append("list")
            elif "-X DELETE" in s:
                out.append("delete")
            elif "uploads.github.com" in s:
                out.append("upload")
            elif "/releases/assets/" in s:
                out.append("get_asset")
            elif "-X POST" in s and "git/refs" in s:
                out.append("create_tag")
            elif "-X PATCH" in s:
                out.append("patch")
            elif "/releases/" in s and "/assets/" not in s and "/tags/" not in s:
                out.append("look_draft")
            elif "/releases/tags/" in s:
                out.append("final_release")
            elif "/git/ref/tags/" in s:
                out.append("final_ref")
            elif "-X POST" in s and s.endswith("releases --input -"):
                out.append("create_draft")
            else:
                out.append("other:" + s)
        return out

    def expected_kinds(self):
        kinds = ["match", "list", "attest", "attest_bom", "create_draft"]
        for name in sorted(self.files):
            kinds += ["upload", "get_asset"]
        kinds += ["create_tag", "look_draft", "patch", "final_release", "final_ref"]
        return kinds

    def assert_good_final(self):
        state = json.loads(self.state_path.read_text())
        self.assertEqual(state["tags"], {self.tag: self.sha})
        rels = state["releases"]
        self.assertEqual(len(rels), 1)
        rel = rels[0]
        self.assertEqual(rel["tag_name"], self.tag)
        self.assertFalse(rel["draft"])
        self.assertTrue(rel["prerelease"])
        self.assertEqual([a["name"] for a in rel["assets"]], sorted(self.files))
        self.assertEqual([a["size"] for a in rel["assets"]], [len(self.files[n]) for n in sorted(self.files)])

    def assert_no_bad_public(self):
        state = json.loads(self.state_path.read_text())
        for r in state["releases"]:
            if r["tag_name"] == self.tag and not r["draft"]:
                self.assertEqual(state["tags"].get(self.tag), self.sha)
                self.assertTrue(r["prerelease"])
                self.assertEqual([a["name"] for a in r["assets"]], sorted(self.files))
                self.assertEqual([a["size"] for a in r["assets"]], [len(self.files[n]) for n in sorted(self.files)])

    def test_right_run(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.kinds(), self.expected_kinds())
        calls = self.log()
        patch = self.kinds().index("patch")
        self.assertTrue(all(not c["public"] for c in calls[:patch]))
        self.assert_good_final()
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

    def test_two_old_drafts_are_deleted(self):
        self.reset()
        for rid in (1, 2):
            self.state["releases"].append({"id": rid, "tag_name": self.tag, "draft": True, "prerelease": True, "assets": []})
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.kinds().count("delete"), 2)
        self.assert_good_final()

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
        self.reset()
        (self.folder / self.list).write_text('{"b":1,"a":2}')
        self.state["signed"]["predicate"] = json.loads((self.folder / self.list).read_text())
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
        self.assertEqual(self.kinds(), ["match", "list", "final_release", "final_ref"])
        self.assert_good_final()

    def test_signature_calls_have_all_words(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        wf = ".github/workflows/release.yml"
        for c in self.log():
            if c["args"][0] != "attestation":
                continue
            a = c["args"]
            for flag, val in [("--repo", self.repo), ("--signer-workflow", self.repo + "/" + wf), ("--source-ref", "refs/heads/main"), ("--source-digest", self.sha)]:
                self.assertIn(flag, a)
                self.assertEqual(a[a.index(flag) + 1], val)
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
        self.assertEqual(body, {"draft": False, "prerelease": True, "make_latest": "false"})

    def test_upload_answer_wrong_name_or_size(self):
        up = self.expected_kinds().index("upload") + 1
        for field, val in [("upload_name", "wrong.txt"), ("upload_size", 999)]:
            with self.subTest(field=field):
                self.reset()
                r = self.call(actions={str(up): {field: val}})
                self.assertEqual(r.returncode, 1)
                self.assertIn("a.txt arrived with another name or size", r.stdout + r.stderr)
                self.assert_no_bad_public()

    def test_id_not_a_number(self):
        cd = self.expected_kinds().index("create_draft") + 1
        up = self.expected_kinds().index("upload") + 1
        cases = [
            ("draft_text", {str(cd): {"draft_id": "x"}}),
            ("draft_true", {str(cd): {"draft_id": True}}),
            ("asset_text", {str(up): {"upload_id": "x"}}),
            ("asset_true", {str(up): {"upload_id": True}}),
        ]
        for name, actions in cases:
            with self.subTest(case=name):
                self.reset()
                r = self.call(actions=actions)
                self.assertEqual(r.returncode, 1)
                self.assert_no_bad_public()

    def make_public(self):
        r = self.call()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.log_path.unlink()
        self.state = json.loads(self.state_path.read_text())

    def assert_draft_wrong(self, over):
        self.reset()
        self.state["draft_over"] = over
        self.save_state()
        r = self.call()
        self.assertEqual(r.returncode, 1)
        self.assertIn("the draft is not what was sent", r.stdout + r.stderr)
        kinds = self.expected_kinds()
        self.assertEqual(self.kinds(), kinds[:kinds.index("patch")])
        state = json.loads(self.state_path.read_text())
        self.assertFalse(any(x["tag_name"] == self.tag and not x["draft"] for x in state["releases"]))

    def test_draft_wrong_before_public(self):
        cases = [
            ("id", {"id": 999}),
            ("draft", {"draft": False}),
            ("prerelease", {"prerelease": False}),
            ("tag", {"tag_name": "other-tag"}),
            ("commit", {"target_commitish": "b" * 40}),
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
        self.assertEqual(self.kinds(), self.expected_kinds()[:-1])

    def test_lost_answer(self):
        four = ["match", "list", "final_release", "final_ref"]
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
                self.assert_good_final()
                if kind == "patch":
                    self.assertEqual(self.kinds(), four)

    def test_another_release_public_already(self):
        three = ["match", "list", "final_release"]
        four = three + ["final_ref"]
        cases = [
            ("digest", {"final_over": {"assets": [{"digest": "sha256:" + "0" * 64}]}}, {}, three),
            ("size", {"final_over": {"assets": [{"size": 999}]}}, {}, three),
            ("name", {"final_over": {"assets": [{"name": "other.txt"}]}}, {}, three),
            ("too_much", {"final_over": {"assets": "more"}}, {}, three),
            ("too_few", {"final_over": {"assets": "fewer"}}, {}, three),
            ("no_prerelease", {"final_over": {"prerelease": False}}, {}, three),
            ("another_id", {"final_over": {"id": 77}}, {}, three),
            ("tag_moved_since", {}, {"4": {"final_sha": "b" * 40}}, four),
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

    def assert_nothing_changes(self, actions, asked, sentence):
        self.save_state()
        before = self.state_path.read_text()
        r = self.call(actions=actions)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.strip(), sentence)
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.kinds(), asked)
        self.assertEqual(self.state_path.read_text(), before)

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


if __name__ == "__main__":
    unittest.main()
