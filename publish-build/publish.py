"""Puts what a job has built and signed onto the page of releases, and makes it public only when it has come back unchanged.

The folder PUBLISH_FOLDER has at most 20 ordinary files. PUBLISH_MAIN is the one that actions/attest has signed, and
PUBLISH_LIST its list of packages in the form of CycloneDX. The release and its tag are called build-COMMIT.

First it asks whether the tag stands at another commit and whether there is a public release already. Then both signatures
have to be there: made by this workflow, on main, for this commit, and on a machine of GitHub. The files go into a draft
that nobody else can see. Each one is fetched again and compared byte for byte. Only then come the tag and the public
pre-release, and both are looked at once more. What is public is never changed. After a stop the same job can run again.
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
    contents = {}
    for name in names:
        path = os.path.join(folder, name)
        try:
            mode = os.stat(path, follow_symlinks=False).st_mode
            need(stat.S_ISREG(mode), BAD)
            with open(path, "rb") as stream:
                contents[name] = stream.read()
        except OSError as error:
            raise Halt(BAD) from error
    try:
        predicate = json.loads(contents[list_name])
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Halt(BAD) from error
    need(isinstance(predicate, dict), BAD)
    return names, contents, predicate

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

def release_is_right(value, release_id, expected):
    need(isinstance(value, dict), FINAL)
    need(value.get("id") == release_id, FINAL)
    need(value.get("draft") is False, FINAL)
    need(value.get("prerelease") is True, FINAL)
    assets = value.get("assets")
    need(isinstance(assets, list), FINAL)
    try:
        found = [(asset["name"], asset["size"]) for asset in assets]
        found.sort()
    except (KeyError, TypeError) as error:
        raise Halt(FINAL) from error
    need(found == expected, FINAL)

def existing(repo, commit, tag, ref_name):
    refs = api(["api", f"repos/{repo}/git/matching-refs/tags/{tag}"])
    need(isinstance(refs, list))
    tag_exists = False
    for item in refs:
        if not isinstance(item, dict):
            continue
        if item.get("ref") != ref_name:
            continue
        tag_exists = True
        message = "the tag stands at another commit"
        need(isinstance(item.get("object"), dict), message)
        need(item["object"].get("sha") == commit, message)
        break
    pages = api(["api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"])
    need(isinstance(pages, list))
    drafts = []
    for page in pages:
        need(isinstance(page, list))
        for release in page:
            need(isinstance(release, dict))
            if release.get("tag_name") != tag:
                continue
            need(release.get("draft") is True, "the release is public already, nothing is changed")
            drafts.append(identifier(release["id"]))
    return tag_exists, drafts

def signatures(folder, main_name, repo, commit, workflow, predicate):
    base = [
        "attestation", "verify", os.path.join(folder, main_name), "--repo", repo,
        "--signer-workflow", f"{repo}/{workflow}", "--source-ref", "refs/heads/main",
        "--source-digest", commit, "--deny-self-hosted-runners", "--format", "json",
    ]
    signed = verification(base)
    need(isinstance(signed, list), SIGN)
    need(len(signed) > 0, SIGN)
    listed = verification(base + ["--predicate-type", "https://cyclonedx.org/bom"])
    need(isinstance(listed, list), BOM)
    wanted = json.dumps(predicate, sort_keys=True, separators=(",", ":"))
    same = False
    for entry in listed:
        try:
            candidate = entry["verificationResult"]["statement"]["predicate"]
        except (KeyError, TypeError):
            continue
        candidate_text = json.dumps(candidate, sort_keys=True, separators=(",", ":"))
        if candidate_text == wanted:
            same = True
            break
    need(same, BOM)

def make_draft(folder, names, contents, repo, commit, tag, drafts):
    for draft_id in drafts:
        out(["api", "-X", "DELETE", f"repos/{repo}/releases/{draft_id}"])
    request = {
        "tag_name": tag, "target_commitish": commit, "name": tag,
        "body": f"Built from commit {commit}.", "draft": True, "prerelease": True,
    }
    created = api(["api", "-X", "POST", f"repos/{repo}/releases", "--input", "-"], payload(request))
    release_id = identifier(created["id"])
    expected = []
    for name in names:
        expected.append((name, len(contents[name])))
        url = f"https://uploads.github.com/repos/{repo}/releases/{release_id}/assets?name={name}"
        asset = api([
            "api", "-X", "POST", url, "-H", "Content-Type:application/octet-stream",
            "--input", os.path.join(folder, name),
        ])
        need(isinstance(asset, dict))
        message = f"{name} arrived with another name or size"
        need(asset.get("name") == name and asset.get("size") == len(contents[name]), message)
        asset_id = identifier(asset.get("id"))
        returned = out([
            "api", f"repos/{repo}/releases/assets/{asset_id}",
            "-H", "Accept:application/octet-stream",
        ])
        need(returned == contents[name], f"{name} came back with other bytes")
    return release_id, expected

def make_public(repo, commit, tag, ref_name, tag_exists, release_id, expected):
    if not tag_exists:
        out(
            ["api", "-X", "POST", f"repos/{repo}/git/refs", "--input", "-"],
            payload({"ref": ref_name, "sha": commit}),
        )
    out(
        ["api", "-X", "PATCH", f"repos/{repo}/releases/{release_id}", "--input", "-"],
        payload({"draft": False, "prerelease": True, "make_latest": "false"}),
    )
    last = api(["api", f"repos/{repo}/releases/tags/{tag}"])
    release_is_right(last, release_id, expected)
    reference = api(["api", f"repos/{repo}/git/ref/tags/{tag}"])
    need(isinstance(reference, dict), FINAL)
    need(isinstance(reference.get("object"), dict), FINAL)
    need(reference["object"].get("sha") == commit, FINAL)

def execute():
    folder, main_name, list_name, repo, commit, workflow = options()
    names, contents, predicate = read_folder(folder, main_name, list_name)
    tag = "build-" + commit
    ref_name = "refs/tags/" + tag
    tag_exists, drafts = existing(repo, commit, tag, ref_name)
    signatures(folder, main_name, repo, commit, workflow, predicate)
    release_id, expected = make_draft(folder, names, contents, repo, commit, tag, drafts)
    make_public(repo, commit, tag, ref_name, tag_exists, release_id, expected)
    hashes = [f"{name}={hashlib.sha256(contents[name]).hexdigest()}" for name in names]
    print(" ".join([tag, commit] + hashes))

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
