"""Which programs do the files of a commit download from the releases at GitHub, and how is osv-scanner asked about one of them?

It sees only an address that stands in a file, on one line, and not what an action or another program fetches by itself.
And nobody is asked about the libraries that were built into a program.
"""

import re
import subprocess
from collections import namedtuple

# How osv-scanner calls each program in its databases. For Go that is the first line of its go.mod.
TABLE = {
    "anchore/grype": {"Go": "github.com/anchore/grype"},
    "caddyserver/caddy": {"Go": "github.com/caddyserver/caddy/v2"},
    "github/gh-actions-lock": {"Go": "github.com/github/gh-actions-lock"},
    "gitleaks/gitleaks": {"Go": "github.com/zricethezav/gitleaks/v8"},
    "google/osv-scanner": {"Go": "github.com/google/osv-scanner/v2"},
    "mikefarah/yq": {"Go": "github.com/mikefarah/yq/v4"},
    "rhysd/actionlint": {"Go": "github.com/rhysd/actionlint"},
    "zizmorcore/zizmor": {"crates.io": "zizmor", "PyPI": "zizmor"},  # its first known hole stood only at PyPI
}
# The name and the text of a lock file with one program in it, for each kind.
FORMS = {
    "Go": ("go.mod", "module programs\nrequire {} v{}\n"),
    "crates.io": (
        "Cargo.lock",
        '[[package]]\nname = "{}"\nversion = "{}"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
    ),
    "PyPI": ("requirements.txt", "{}=={}\n"),
}
# The first group is OWNER/NAME. It takes everything else too, so a variable there is red and not passed over.
ADDRESS = re.compile(r"""github\.com/((?:(?!github\.com/).)*?)/releases/(?:latest/download|download(?:/([^/\s"'`]*))?)""", re.IGNORECASE)
FIXED = re.compile(r"(?=.*\d)[\w.+-]+")
# osv-scanner takes 1.2 for 1.2.0, and in a Cargo.lock it takes 2026-12-31 for a version that is newer than every hole.
VERSION = re.compile(r"\D*(\d+\.\d+\.\d+([-+].+)?)")

# The name is in small letters, and as_written is the same one with the letters of the address.
Download = namedtuple("Download", "file name tag as_written")


def find(commit, stop):
    """Every download in a commit, in the order of the files, the names and the tags. Without a tag it has an empty one."""
    words = ["git", "grep", "-zai", "--full-name", "--no-color", "-e", "github.com", commit, "--", ":/"]
    done = subprocess.run(words, capture_output=True, check=False)
    said, errors = (text.decode(errors="backslashreplace") for text in (done.stdout, done.stderr))
    # It ends with 1 when there is nothing, and also when it could not read a file. Only its errors tell that.
    if done.returncode not in (0, 1) or errors:
        stop(f"git could not look for downloads in every file of {commit}: {errors.strip() or done.returncode}")
    found = {}
    for place, line in re.findall(r"([^\0]+)\0(.*)\n", said):
        file = place.removeprefix(f"{commit}:")
        if not re.search(r"(?i:\.(md|rst|adoc))\Z|(^|/)MODULE\.bazel\.lock\Z", file):
            found |= {(file, name.lower(), tag): name for name, tag in ADDRESS.findall(line)}
    return [Download(*key, name) for key, name in sorted(found.items())]


def fixed(tag):
    """Does it always mean the same version? A variable does not, and neither does the newest one."""
    return FIXED.fullmatch(tag)


def locks(download):
    """The names and the texts of the lock files with only this program in them. There is none if osv-scanner cannot be asked about it."""
    version = VERSION.fullmatch(download.tag)
    if download.name not in TABLE or not fixed(download.tag) or not version:
        return []
    forms = [(*FORMS[kind], name) for kind, name in TABLE[download.name].items()]
    return [(file, text.format(name, version[1])) for file, text, name in forms]
