"""Puts what a job has built and signed onto the page of releases, and makes it public only when it has come back unchanged.

The folder PUBLISH_FOLDER has at most 20 ordinary files. One signed statement names every file in it with its checksum.
PUBLISH_MAIN is the one that actions/attest has signed, and
PUBLISH_LIST its list of packages in the form of CycloneDX. The release and its tag are called build-COMMIT.

First it asks whether the tag stands at another commit and whether there is a public release already. Then both signatures
have to be there: made by this workflow, on main, for this commit, and on a machine of GitHub. The files go into a draft
that nobody else can see; older drafts are left alone and nothing is deleted. Each one is fetched again and compared
byte for byte. Only then come the tag and the public pre-release. The answer that makes it public and the two answers after
it are checked against what was looked at. If one shows a concurrent change, only the release this run has made public
becomes a draft again. A command that cannot be finished takes nothing back. What was public before is never changed.
After a stop the same job can run again.
"""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys

BAD = "the input is not right"
GENERAL = "the command could not be finished"
SIGN = "the file is not signed as what was built"
BOM = "the list of packages is not the signed one"
FINAL = "the release is not what was looked at"
DRAFT = "the draft is not what was sent"
PUBLIC = "another release is public already, nothing is changed"

class Halt(Exception):
    pass

def need(test, message=GENERAL):
    if not test:
        raise Halt(message)

def identifier(value):
    need(isinstance(value, int) and not isinstance(value, bool))
    return value

def options():
    folder, main_name, list_name, repo, commit, run = (os.environ.get(name, "") for name in (
        "PUBLISH_FOLDER", "PUBLISH_MAIN", "PUBLISH_LIST", "GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_WORKFLOW_REF",
    ))
    # OWNER/NAME/.github/workflows/FILE.yml@refs/heads/main: the workflow that runs now. Nobody can name another one.
    workflow = run.removeprefix(f"{repo}/").removesuffix("@refs/heads/main")
    need(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) is not None, BAD)
    need(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, BAD)
    need(re.fullmatch(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml", workflow) is not None, BAD)
    need(run == f"{repo}/{workflow}@refs/heads/main", BAD)
    return folder, main_name, list_name, repo, commit, workflow

def check_sizes(folder, names):
    total = 0
    for name in names:
        path = os.path.join(folder, name)
        try:
            info = os.stat(path, follow_symlinks=False)
        except OSError as error:
            raise Halt(BAD) from error
        need(stat.S_ISREG(info.st_mode), BAD)
        need(info.st_size <= 200 * 1024 * 1024, BAD)
        total += info.st_size
    need(total <= 500 * 1024 * 1024, BAD)

def read_contents(folder, names):
    contents = {}
    for name in names:
        path = os.path.join(folder, name)
        try:
            with open(path, "rb") as stream:
                contents[name] = stream.read()
        except OSError as error:
            raise Halt(BAD) from error
    return contents

def read_folder(folder, main_name, list_name):
    try:
        names = sorted(os.listdir(folder))
    except OSError as error:
        raise Halt(BAD) from error
    need(len(names) <= 20, BAD)
    need(all(re.fullmatch(
        r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", name
    ) is not None for name in names), BAD)
    need(main_name in names, BAD)
    need(list_name in names, BAD)
    check_sizes(folder, names)
    contents = read_contents(folder, names)
    try:
        predicate = json.loads(contents[list_name])
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Halt(BAD) from error
    need(isinstance(predicate, dict), BAD)
    return names, contents, predicate

def expectations(names, contents):
    expected = []
    for name in names:
        digest = hashlib.sha256(contents[name]).hexdigest()
        expected.append({"name": name, "size": len(contents[name]), "digest": "sha256:" + digest})
    return expected

def report(tag, commit, expected):
    hashes = [f"{asset['name']}={asset['digest'][7:]}" for asset in expected]
    print(" ".join([tag, commit] + hashes))

def gh(words, data=None):
    try:
        return subprocess.run(
            ["gh", *words], input=data or b"", stdout=subprocess.PIPE, stderr=None,
            timeout=300, check=False, shell=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise Halt(GENERAL) from error

def out(words, data=None):
    result = gh(words, data)
    need(result.returncode == 0)
    return result.stdout

def api(words, data=None):
    try:
        return json.loads(out(words, data))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Halt(GENERAL) from error

def payload(value):
    return json.dumps(value, separators=(",", ":")).encode()

def verification(words):
    try:
        result = gh(words)
        if result.returncode == 0:
            return json.loads(result.stdout)
    except (Halt, UnicodeDecodeError, json.JSONDecodeError):
        pass
    return None

def check_assets(value, wanted, fields, message):
    assets = value.get("assets")
    need(isinstance(assets, list), message)
    try:
        found = [tuple(asset[field] for field in fields) for asset in assets]
        found.sort()
    except (KeyError, TypeError) as error:
        raise Halt(message) from error
    need(found == sorted(wanted), message)

def release_is_right(value, release_id, expected, message=FINAL):
    need(isinstance(value, dict), message)
    need(value.get("id") == release_id, message)
    need(value.get("draft") is False, message)
    need(value.get("prerelease") is True, message)
    wanted = [(asset["name"], asset["size"], asset["digest"]) for asset in expected]
    check_assets(value, wanted, ("name", "size", "digest"), message)

def draft_is_right(value, release_id, expected, commit, tag):
    need(isinstance(value, dict), DRAFT)
    need(value.get("id") == release_id, DRAFT)
    need(value.get("draft") is True, DRAFT)
    need(value.get("prerelease") is True, DRAFT)
    need(value.get("tag_name") == tag, DRAFT)
    need(value.get("target_commitish") == commit, DRAFT)
    wanted = [
        (asset["id"], asset["name"], asset["size"], "uploaded", asset["digest"])
        for asset in expected
    ]
    check_assets(value, wanted, ("id", "name", "size", "state", "digest"), DRAFT)

def tag_state(repo, commit, tag, ref_name):
    refs = api(["api", f"repos/{repo}/git/matching-refs/tags/{tag}"])
    need(isinstance(refs, list))
    for item in refs:
        if not isinstance(item, dict):
            continue
        if item.get("ref") != ref_name:
            continue
        message = "the tag stands at another commit"
        need(isinstance(item.get("object"), dict), message)
        need(item["object"].get("sha") == commit, message)
        return True
    return False

def release_lists(repo, tag):
    pages = api(["api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"])
    need(isinstance(pages, list))
    drafts = []
    for page in pages:
        need(isinstance(page, list))
        for release in page:
            need(isinstance(release, dict))
            if release.get("tag_name") != tag:
                continue
            if release.get("draft") is not True:
                return drafts, release
            drafts.append(identifier(release["id"]))
    return drafts, None

def existing(repo, commit, tag, ref_name):
    tag_exists = tag_state(repo, commit, tag, ref_name)
    drafts, public = release_lists(repo, tag)
    return tag_exists, drafts, public

def subject_matches(entry, expected):
    try:
        subject = entry["verificationResult"]["statement"]["subject"]
        found = [(item["name"], item["digest"]["sha256"]) for item in subject]
        wanted = [(item["name"], item["digest"][7:]) for item in expected]
        return sorted(found) == sorted(wanted)
    except (KeyError, TypeError):
        return False

def signatures(folder, main_name, repo, commit, workflow, predicate, expected):
    base = [
        "attestation", "verify", os.path.join(folder, main_name), "--repo", repo,
        "--signer-workflow", f"{repo}/{workflow}", "--source-ref", "refs/heads/main",
        "--source-digest", commit, "--deny-self-hosted-runners", "--format", "json",
    ]
    signed = verification(base)
    need(isinstance(signed, list), SIGN)
    need(any(subject_matches(entry, expected) for entry in signed), SIGN)
    listed = verification(base + ["--predicate-type", "https://cyclonedx.org/bom"])
    need(isinstance(listed, list), BOM)
    wanted = json.dumps(predicate, sort_keys=True, separators=(",", ":"))
    main = [item for item in expected if item["name"] == main_name]
    for entry in listed:
        if not subject_matches(entry, main):
            continue
        try:
            candidate = entry["verificationResult"]["statement"]["predicate"]
        except (KeyError, TypeError):
            continue
        candidate_text = json.dumps(candidate, sort_keys=True, separators=(",", ":"))
        if candidate_text == wanted:
            return
    need(False, BOM)

def upload(repo, release_id, contents, item):
    name = item["name"]
    url = f"https://uploads.github.com/repos/{repo}/releases/{release_id}/assets?name={name}"
    asset = api([
        "api", "-X", "POST", url, "-H", "Content-Type:application/octet-stream",
        "-H", f"Content-Length:{item['size']}", "--input", "-",
    ], contents[name])
    need(isinstance(asset, dict))
    message = f"{name} arrived with another name or size"
    need(asset.get("name") == name and asset.get("size") == item["size"], message)
    item["id"] = identifier(asset.get("id"))
    returned = out([
        "api", f"repos/{repo}/releases/assets/{item['id']}",
        "-H", "Accept:application/octet-stream",
    ])
    need(returned == contents[name], f"{name} came back with other bytes")

def make_draft(contents, repo, commit, tag, expected):
    request = {
        "tag_name": tag, "target_commitish": commit, "name": tag,
        "body": f"Built from commit {commit}.", "draft": True, "prerelease": True,
    }
    created = api(["api", "-X", "POST", f"repos/{repo}/releases", "--input", "-"], payload(request))
    release_id = identifier(created["id"])
    for item in expected:
        upload(repo, release_id, contents, item)
    return release_id

def public_answer_is_right(value, release_id, expected, commit, tag):
    need(isinstance(value, dict), FINAL)
    need(value.get("id") == release_id, FINAL)
    need(value.get("tag_name") == tag, FINAL)
    need(value.get("target_commitish") == commit, FINAL)
    need(value.get("draft") is False, FINAL)
    need(value.get("prerelease") is True, FINAL)
    wanted = [
        (asset["id"], asset["name"], asset["size"], "uploaded", asset["digest"])
        for asset in expected
    ]
    check_assets(value, wanted, ("id", "name", "size", "state", "digest"), FINAL)

def look_at_public(repo, commit, tag, release_id, expected, message=FINAL):
    last = api(["api", f"repos/{repo}/releases/tags/{tag}"])
    release_is_right(last, release_id, expected, message)
    reference = api(["api", f"repos/{repo}/git/ref/tags/{tag}"])
    need(isinstance(reference, dict), message)
    need(isinstance(reference.get("object"), dict), message)
    need(reference["object"].get("sha") == commit, message)

def undo_public(repo, release_id):
    try:
        result = gh([
            "api", "-X", "PATCH", f"repos/{repo}/releases/{release_id}", "--input", "-",
        ], payload({"draft": True}))
        reverted = result.returncode == 0
    except Halt:
        reverted = False
    if reverted:
        raise Halt(FINAL + ", it is a draft again")
    raise Halt(FINAL + ", and it is still public")

def make_public(repo, commit, tag, ref_name, tag_exists, release_id, expected):
    if not tag_exists:
        out(
            ["api", "-X", "POST", f"repos/{repo}/git/refs", "--input", "-"],
            payload({"ref": ref_name, "sha": commit}),
        )
    draft = api(["api", f"repos/{repo}/releases/{release_id}"])
    draft_is_right(draft, release_id, expected, commit, tag)
    request = {
        "tag_name": tag, "target_commitish": commit, "name": tag,
        "body": f"Built from commit {commit}.", "draft": False, "prerelease": True,
        "make_latest": "false",
    }
    try:
        published = api([
            "api", "-X", "PATCH", f"repos/{repo}/releases/{release_id}", "--input", "-",
        ], payload(request))
        public_answer_is_right(published, release_id, expected, commit, tag)
        look_at_public(repo, commit, tag, release_id, expected)
    except Halt as error:
        if str(error) != FINAL:
            raise
        undo_public(repo, release_id)

def execute():
    folder, main_name, list_name, repo, commit, workflow = options()
    names, contents, predicate = read_folder(folder, main_name, list_name)
    expected = expectations(names, contents)
    tag = "build-" + commit
    ref_name = "refs/tags/" + tag
    tag_exists, drafts, public = existing(repo, commit, tag, ref_name)
    signatures(folder, main_name, repo, commit, workflow, predicate, expected)
    if public is not None:
        look_at_public(repo, commit, tag, public.get("id"), expected, PUBLIC)
    else:
        release_id = make_draft(contents, repo, commit, tag, expected)
        make_public(repo, commit, tag, ref_name, tag_exists, release_id, expected)
    report(tag, commit, expected)
    if drafts:
        print(f"older drafts with this tag: {len(drafts)}", file=sys.stderr)

def main():
    try:
        execute()
        return 0
    except Halt as error:
        message = str(error)
    except Exception:
        message = GENERAL
    print(message, file=sys.stderr)
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
