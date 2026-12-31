"""A gh that plays GitHub: it keeps the tags and the releases in a file, and it writes down each question."""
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
    if isinstance(over, list):  # no release at all
        return over
    over = dict(over or {})
    want = over.pop("assets", None)
    rows = over.pop("rows", ans["assets"])
    if want == "more":
        rows = rows + [{"id": 999, "name": "x.bin", "size": 1, "state": "uploaded", "digest": "sha256:x"}]
    elif want == "fewer":
        rows = rows[:-1]
    elif want:
        rows = [dict(r, **o) for r, o in zip(rows, want)] + rows[len(want):]
    ans.update(over)
    ans["assets"] = rows
    return ans

def tag_ans(ref, sha, over):
    if isinstance(over, list):  # no tag at all
        return over
    words = {"ref": ref, "sha": sha, "type": "commit"} | over
    return {"ref": words.pop("ref"), "object": words.get("object", words)}

if act.get("fail"):
    code = 1
    text = act.get("stderr", "fake failure")
elif args[0] == "attestation":
    path = args[2]
    ptype = args[args.index("--predicate-type") + 1] if "--predicate-type" in args else None
    signed = s.get("signed") or {}
    if act.get("attest_empty_list"):
        payload = "[]"
    elif act.get("attest_exit1_good"):
        payload = json.dumps([{"verificationResult": {"statement": {
            "predicate": signed.get("predicate"), "predicateType": signed.get("kind"), "subject": signed.get("subject"),
        }}}])
        code = 1
        text = "exit 1 with good stdout"
    elif signed.get("path") != path or sha256_file(path) != signed.get("sha256"):
        code = 1
        text = "not signed"
    elif ptype is not None and signed.get("kind") != ptype:
        code = 1
        text = "wrong predicate kind"
    else:
        subject = signed.get("bom_subject") if ptype is not None else signed.get("subject")
        right = {
            "predicate": signed.get("predicate"),
            "predicateType": ptype if ptype is not None else signed.get("kind"),
            "subject": subject,
        }
        entries = [{"verificationResult": {"statement": m}} for m in signed.get("more", [])]
        entries.append({"verificationResult": {"statement": right}})
        payload = json.dumps(entries)
elif args[0] == "api":
    rest = args[1:]
    joined = " ".join(rest)
    if "matching-refs/tags/" in joined:
        over = {TAG: s.get("match_over", {})}
        payload = json.dumps([tag_ans("refs/tags/" + t, sh, over.get(t, {})) for t, sh in s.get("tags", {}).items()])
    elif "--paginate" in rest and "/releases?per_page=100" in joined:
        rows = [
            {"id": r["id"], "tag_name": r["tag_name"], "draft": r["draft"], "prerelease": r.get("prerelease", False)}
            for r in s.get("releases", [])
        ]
        payload = json.dumps(s.get("release_pages") or [rows])
    elif rest[0] == "-X" and rest[1] == "DELETE" and "/releases/" in rest[2]:
        rid = int(rest[2].rsplit("/", 1)[1])
        s["releases"] = [r for r in s.get("releases", []) if r["id"] != rid]
        payload = "{}"
    elif rest[0] == "-X" and rest[1] == "POST" and rest[2].startswith("repos/") and rest[2].endswith("/releases"):
        body = json.loads(stdin.decode("utf-8") or "{}")
        rid = max([r["id"] for r in s.get("releases", [])], default=0) + 1
        rel = {
            "id": rid, "tag_name": body["tag_name"], "target_commitish": body["target_commitish"], "name": body["name"],
            "body": body["body"], "draft": body["draft"], "prerelease": body["prerelease"], "assets": [],
        }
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
        payload = json.dumps({
            "id": act.get("upload_id", aid), "name": act.get("upload_name", name),
            "size": act.get("upload_size", len(stdin)),
        })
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
            payload = json.dumps(tag_ans(ref, body["sha"], s.get("make_over", {})))
    elif rest[0] == "-X" and rest[1] == "PATCH" and "/releases/" in rest[2]:
        rid = int(rest[2].rsplit("/", 1)[1])
        body = json.loads(stdin.decode("utf-8") or "{}")
        rel = find_release(rid)
        if body == {"draft": True}:
            s["took_back"] = True
            rel["draft"] = not s.get("take_back_lied")
            payload = json.dumps({"id": rid, "draft": not rel["draft"], "prerelease": True})  # never what is true
        else:
            if act.get("side") == "change_draft":
                rel["tag_name"] = "other-" + TAG
                rel["target_commitish"] = "b" * 40
                rel["prerelease"] = False
            if act.get("side") == "other_public":
                other_id = max([r["id"] for r in s.get("releases", [])], default=0) + 1
                other = {
                    "id": other_id, "tag_name": rel["tag_name"], "draft": False, "prerelease": True,
                    "target_commitish": rel["target_commitish"],
                    "assets": [dict(a) for a in rel.get("assets", [])],
                }
                s.setdefault("releases", []).append(other)
            clash = any(
                r.get("tag_name") == rel.get("tag_name") and not r.get("draft") and r["id"] != rid
                for r in s.get("releases", [])
            )
            if clash:
                code = 1
                text = "already_exists"
            else:
                for key, value in body.items():
                    rel[key] = value
                if s.get("swap"):
                    for a in rel.get("assets", []):
                        if a["name"] == s["swap"]:
                            a["content"] = base64.b64encode(b"other").decode("ascii")
                            a["size"] = len(b"other")
                ans = {"id": rel["id"], "draft": rel["draft"], "prerelease": rel["prerelease"]}
                ans["tag_name"] = rel["tag_name"]
                ans["target_commitish"] = rel.get("target_commitish")
                ans["assets"] = [asset_row(a) for a in rel.get("assets", [])]
                payload = json.dumps(over_ans(ans, s.get("patch_over", {})))
    elif rest[0].startswith("repos/") and "/releases/tags/" in rest[0]:
        tag = rest[0].rsplit("/", 1)[1]
        rel = next((r for r in s.get("releases", []) if r["tag_name"] == tag and not r.get("draft")), None)
        if rel is None:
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
        over = "draft_over_last" if s.get("took_back") else "draft_over"
        payload = json.dumps(over_ans(ans, s.get(over, {})))
    elif rest[0].startswith("repos/") and "/git/ref/tags/" in rest[0]:
        tag = rest[0].rsplit("/", 1)[1]
        if tag in s.get("tags", {}):
            sha = act.get("final_sha", s["tags"][tag])
            payload = json.dumps(tag_ans("refs/tags/" + tag, sha, s.get("ref_over", {})))
        else:
            code = 1
            text = "ref not found"
    else:
        code = 2
        text = "unknown api call: " + joined
else:
    code = 2
    text = "unknown call"

if "says" in act:  # the words themselves, as they are
    payload = act["says"]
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


class Played(unittest.TestCase):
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
        self.files = {"a.txt": b"alpha", "bom.json": b'{"a":2,"b":1}', "main.bin": b"\x1f\x8b\x00\xffmain"}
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
                "subject": [
                    {"name": n, "digest": {"sha256": hashlib.sha256(d).hexdigest()}}
                     for n, d in sorted(self.files.items())
                ],
                "bom_subject": [
                    {"name": self.main, "digest": {"sha256": hashlib.sha256(self.files[self.main]).hexdigest()}}
                ],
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
                body = json.loads(c["stdin"]) if c["stdin"] else {}
                out.append("take_back" if body == {"draft": True} else "patch")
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
        public = [rel for rel in state["releases"] if not rel["draft"]]  # a draft of a run that was stopped stays
        self.assertEqual(len(public), 1)
        rel = public[0]
        self.assertEqual(rel["tag_name"], self.tag)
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

    def assert_nothing_changes(self, actions, asked, sentence):
        self.save_state()
        before = self.state_path.read_text()
        r = self.call(actions=actions)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.strip(), sentence)
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.kinds(), asked)
        self.assertEqual(self.state_path.read_text(), before)
