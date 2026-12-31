"""Puts what a job has built and signed onto the page of releases, and makes it public only when it has come back unchanged.

The folder PUBLISH_FOLDER has at most 20 ordinary files. One signed statement names every file in it with its checksum.
This program opens each file once, and it checks and reads it while it is open. gh opens PUBLISH_MAIN once more to find
the statement, but that has to name the bytes that were read here. PUBLISH_MAIN is the one that actions/attest has
signed, and PUBLISH_LIST its list of packages in the form of CycloneDX. The release and its tag are called build-COMMIT.

First it asks whether the tag stands at another commit and whether there is a public release already. Then both signatures
have to be there: made by this workflow, on main, for this commit, and on a machine of GitHub. The files go into a draft
that nobody else can see; older drafts are left alone and nothing is deleted. Each one is fetched again and compared
byte for byte. Only then come the tag and the public pre-release. The answer that makes it public and the two answers after
it are checked against what was looked at. If one shows a concurrent change, only the release this run has made public
is turned back into a draft. It is asked for once more then, and only what this answer says about it is believed.
A command that cannot be finished takes nothing back. What was public before is never changed.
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

def same(value, wanted):
    """The same kind and the same value. For Python True and 1.0 are the same as 1."""
    return type(value) is type(wanted) and value == wanted

def identifier(value, message=GENERAL):
    need(type(value) is int, message)
    need(value > 0, message)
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

def read_contents(folder, names):
    contents = {}
    total = 0
    for name in names:
        try:
            # Without O_NONBLOCK a pipe would make it wait until somebody writes.
            descriptor = os.open(os.path.join(folder, name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(descriptor)
                need(stat.S_ISREG(info.st_mode), BAD)
                need(info.st_size <= 200 * 1024 * 1024, BAD)
                total += info.st_size
                need(total <= 500 * 1024 * 1024, BAD)
                contents[name] = stream.read(info.st_size + 1)
                need(len(contents[name]) == info.st_size, BAD)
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
        expected.append({"name": name, "size": len(contents[name]), "state": "uploaded", "digest": "sha256:" + digest})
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
    except (ValueError, RecursionError) as error:
        raise Halt(GENERAL) from error

def payload(value):
    return json.dumps(value, separators=(",", ":")).encode()

def attempt(words, data=None):
    try:
        return api(words, data)
    except Halt:
        return None

def check_assets(value, expected, message):
    assets = value.get("assets")
    need(isinstance(assets, list), message)
    need(all(isinstance(asset, dict) for asset in assets), message)
    need(len(assets) == len(expected), message)
    numbers = set()
    for wanted in expected:
        found = [asset for asset in assets if same(asset.get("name"), wanted["name"])]
        need(len(found) == 1, message)
        # The right number is known, and among these words, only for a file that this run has sent.
        for word, right in wanted.items():
            need(same(found[0].get(word), right), message)
        numbers.add(identifier(found[0].get("id"), message))
    need(len(numbers) == len(expected), message)

def release_words(commit, tag, draft):
    """What the release says about itself, in the request and in every answer."""
    return {
        "tag_name": tag, "target_commitish": commit, "name": tag,
        "body": f"Built from commit {commit}.", "draft": draft, "prerelease": True,
    }

def release_is_right(value, release_id, expected, commit, tag, message=FINAL, draft=False):
    need(isinstance(value, dict), message)
    for name, word in ({"id": release_id} | release_words(commit, tag, draft)).items():
        need(same(value.get(name), word), message)
    check_assets(value, expected, message)

def tag_is_right(value, commit, ref_name, message):
    need(isinstance(value, dict), message)
    need(value.get("ref") == ref_name, message)
    need(isinstance(value.get("object"), dict), message)
    need(value["object"].get("sha") == commit, message)
    need(value["object"].get("type") == "commit", message)

def tag_state(repo, commit, tag, ref_name):
    refs = api(["api", f"repos/{repo}/git/matching-refs/tags/{tag}"])
    need(isinstance(refs, list))
    for item in refs:
        if not isinstance(item, dict):
            continue
        if item.get("ref") != ref_name:
            continue
        tag_is_right(item, commit, ref_name, "the tag stands at another commit")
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
                return drafts, identifier(release["id"])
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
    # Not --signer-workflow: that compares only the beginning, so release.ymlx would pass for release.yml.
    base = [
        "attestation", "verify", os.path.join(folder, main_name), "--repo", repo,
        "--cert-identity", f"https://github.com/{repo}/{workflow}@refs/heads/main", "--source-ref", "refs/heads/main",
        "--source-digest", commit, "--deny-self-hosted-runners", "--format", "json",
    ]
    signed = attempt(base)
    need(isinstance(signed, list), SIGN)
    need(any(subject_matches(entry, expected) for entry in signed), SIGN)
    listed = attempt(base + ["--predicate-type", "https://cyclonedx.org/bom"])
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
    need(same(asset.get("name"), name), message)
    need(same(asset.get("size"), item["size"]), message)
    item["id"] = identifier(asset.get("id"))
    returned = out([
        "api", f"repos/{repo}/releases/assets/{item['id']}",
        "-H", "Accept:application/octet-stream",
    ])
    need(returned == contents[name], f"{name} came back with other bytes")

def make_draft(contents, repo, commit, tag, expected):
    request = release_words(commit, tag, True)
    created = api(["api", "-X", "POST", f"repos/{repo}/releases", "--input", "-"], payload(request))
    release_id = identifier(created["id"])
    for item in expected:
        upload(repo, release_id, contents, item)
    return release_id

def look_at_public(repo, commit, tag, release_id, expected, message=FINAL):
    last = api(["api", f"repos/{repo}/releases/tags/{tag}"])
    release_is_right(last, release_id, expected, commit, tag, message)
    reference = api(["api", f"repos/{repo}/git/ref/tags/{tag}"])
    tag_is_right(reference, commit, "refs/tags/" + tag, message)

def undo_public(repo, release_id):
    address = f"repos/{repo}/releases/{release_id}"
    attempt(["api", "-X", "PATCH", address, "--input", "-"], payload({"draft": True}))
    # Whatever the answer to that was, only what is seen now counts.
    release = attempt(["api", address])
    message = FINAL + ", and nobody knows whether it is still public"
    if isinstance(release, dict):
        if same(release.get("id"), release_id):
            if release.get("draft") is True:
                message = FINAL + ", it is a draft again"
            if release.get("draft") is False:
                message = FINAL + ", and it is still public"
    raise Halt(message)

def make_public(repo, commit, tag, ref_name, tag_exists, release_id, expected):
    if not tag_exists:
        created = api(
            ["api", "-X", "POST", f"repos/{repo}/git/refs", "--input", "-"],
            payload({"ref": ref_name, "sha": commit}),
        )
        tag_is_right(created, commit, ref_name, GENERAL)
    draft = api(["api", f"repos/{repo}/releases/{release_id}"])
    release_is_right(draft, release_id, expected, commit, tag, DRAFT, draft=True)
    request = release_words(commit, tag, False) | {"make_latest": "false"}
    try:
        published = api([
            "api", "-X", "PATCH", f"repos/{repo}/releases/{release_id}", "--input", "-",
        ], payload(request))
        release_is_right(published, release_id, expected, commit, tag)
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
        look_at_public(repo, commit, tag, public, expected, PUBLIC)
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
