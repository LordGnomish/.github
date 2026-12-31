#!/usr/bin/env python3
"""Is everything there that a page names? It reads every page (.md) that git has in HEAD, and compares it with HEAD. It only reads.

Red is a page that names something that is not there. These forms are read:

- a link [words](address), a picture ![words](address), and an address that stands further down, [words]: address. The file or
  the folder has to be there. With #some-words behind it, a heading with this name has to be there too. A heading begins with #,
  or a line of = or - stands below it, and GitHub gives it its name. In html, <h2>words</h2> in one line, an id and a name count.
- a path in `code`, or in a block of code between lines of ``` or ~~~, like src/main.rs. It has a / in it, and nothing but
  letters, digits, _ . + and -. It begins at the root, in the folder of the page or in one between them. If it is not there, it is
  red only with its first folder at the root and a point in its last part. Anything else may be a branch, or another project.
- what a pull request takes away, as long as code still names it. For that a name like tests.py is enough.
- a package that a cargo command in code names with -p or --package. A Cargo.toml or a Cargo.lock has to have it.

Not read is a page that is only a link in git, an address in html, any other name in code without a /, and code that only has four
blanks in front of it: that is taken for text. Left alone is what nobody can know here:

- an address in the web, one that leads out of the repository, and one with * < > { } $ or ... in it, because it stands for many
- code behind cd, git clone, git checkout and git switch, because it speaks about another place
- code in the words of a link, because there the address counts. So a file of another project or of an earlier commit gets a link
- a list like .github/documents.toml in code, because a repository may do without it

A page that is the record of one day can be left out, because nobody changes it later. .github/documents.toml names it:

    [[record]]
    path = "docs/records/2026-12-27-status.md"
    sha256 = "..."  # of exactly this content
    reason = "It says what was there on that day."

An entry is for exactly this and for nothing else. It counts only when exactly the same one stands in the base too. So nobody
changes a page and excuses it in one step: a page has to be right on the day on which it comes, and before something goes away that
it names, its entry comes in a pull request of its own. When the page is gone or has another content, the entry is red until
somebody deletes it. The headings of such a page count, so a link to it is read like any other. This prints the entries for all
pages in a folder: documents.py --entries FOLDER REASON
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath
from posixpath import dirname, join, normpath
from urllib.parse import unquote

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import read_pages

LIST = ".github/documents.toml"
MOST_LINES = 100
WEB = re.compile(r"[a-zA-Z][\w+.-]*:|//")
MANY = re.compile(r"[*<>{}$]|\.\.\.")
# One word in code, and the path in it: with a / or at least a point. ./ can stand in front of it, and :42 or #L7 behind it.
WORD = re.compile(r"""[^\s"'`()\[\],;=|&]+""")
PATH = re.compile(r"(?:\./)?(?P<path>[\w.+-]+(?:(?:/[\w.+-]+)+|\.[\w+-]+))/?(?:[:#].*)?[.!?]*")
MAY_BE_MISSING = re.compile(r"\.github/[\w-]+\.toml")
ELSEWHERE = re.compile(r"\(cd\s[^)]*\)|\b(?:cd|git (?:clone|checkout|switch))\s[\s\S]*")
CARGO = re.compile(r"\bcargo\s(?:(?! -- )(?:[^;&|\n]|(?<=\\)\n))*")  # up to its end, or up to --, because the rest is not for cargo
PACKAGE = re.compile(r"""\s(?:-p[\s=]*|--package[\s=]+)["']?(?P<name>[\w-]+)(?=[\s"'@:]|$)""")


class Bad(Exception):
    """Why this is red, in words."""


def git(*words):
    """What git says. Something that was put in the place of a commit, a tree or a file with git replace does not count."""
    done = subprocess.run(["git", *words], env=os.environ | {"GIT_NO_REPLACE_OBJECTS": "1"}, capture_output=True, check=False)
    if done.returncode:
        raise Bad(f"git {words[0]} does not work: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def files_of(commit):
    """The ordinary files of a commit, with the number that git has for their content. Then every path in it, also of a folder or a link."""
    listing = git("ls-tree", "-r", "-z", "--full-tree", commit).decode(errors="surrogateescape")
    found = re.findall(r"(\d+) \w+ (\w+)\t([^\0]+)\0", listing)
    there = {str(place) for _, _, path in found for place in (path, *PurePosixPath(path).parents)}
    return {path: number for mode, number, path in found if mode in ("100644", "100755")}, there


def pages_in(files):
    """The content of every page. What git has for a link is no page."""
    return {path: git("cat-file", "blob", number) for path, number in files.items() if path.lower().endswith(".md")}


def entries_in(files):
    """The reason of each entry, by its path and its SHA-256. When the list is not right, this is a ValueError."""
    if LIST not in files:
        return {}
    found = {}
    for name, entries in tomllib.loads(git("cat-file", "blob", files[LIST]).decode()).items():
        if name != "record" or not isinstance(entries, list):
            raise ValueError(f"it has [[record]], and not {name!r}")
        for entry in entries:
            if not isinstance(entry, dict) or sorted(entry) != ["path", "reason", "sha256"]:
                raise ValueError(f"an entry has path, sha256 and reason, and nothing else: {entry!r}")
            if not all(isinstance(text, str) and text.strip() for text in entry.values()):
                raise ValueError(f"everything in an entry has to be a text with something in it: {entry!r}")
            if (what := (entry["path"], entry["sha256"])) in found:
                raise ValueError(f"two entries are for {entry['path']!r}")
            found[what] = entry["reason"]
    return found


def left_out(files, old, sums):
    """The reason for each page that is left out. Then what is wrong with the list, and which entries do not count yet."""
    try:
        earlier = entries_in(old)
    except ValueError:
        earlier = {}
    try:
        entries = entries_in(files)
    except ValueError as why:
        return {}, [f"{LIST} is not right: {why}"], []
    reasons, red, new = {}, [], []
    for (path, checksum), reason in entries.items():
        if sums.get(path) != checksum:
            red.append(f"{LIST}: the entry for {path} is not needed, because there is no page with this content. Delete it")
        elif earlier.get((path, checksum)) != reason:
            new.append(f"{LIST}: the entry for {path} is new here. It counts as soon as the base has it")
        else:
            reasons[path] = reason
    return reasons, red, new


def wrong_link(page, address, there, names):
    """What an address in this page means and HEAD does not have, in words, or nothing."""
    if WEB.match(address) or MANY.search(address):
        return None
    place, _, heading = address.partition("#")
    place, heading = unquote(place.partition("?")[0]), unquote(heading)
    path = normpath(join(dirname(page), place).lstrip("/")) if place else page
    if path.split("/")[0] == "..":
        return None
    if path not in there:
        return f"no such file or folder: {path}"
    # Capital letters make no difference for GitHub, and #L7 is a line.
    if heading and path in names and not re.match(r"L\d", heading) and heading.lower() not in names[path]:
        return f"no such heading: {path}#{heading}"
    return None


def wrong_code(page, words, there, before, packages):
    """What this code in a page names and HEAD does not have, in words, each with its place in the code. before is what the base has."""
    words = ELSEWHERE.sub(read_pages.blank, words)
    folders = PurePosixPath(page).parents
    for word in WORD.finditer(words):
        found = PATH.fullmatch(word[0])
        if not found or ".." in found["path"] or MAY_BE_MISSING.fullmatch(found["path"]):
            continue
        path = found["path"].rstrip("./")
        first, _, last = path.partition("/")
        may_be = {str(folder / path) for folder in folders}
        # What the base has is ours. Anything else is a guess, so it needs its first folder at the root and a point in its last part.
        if not may_be & there and (may_be & before or first in there and "." in last.split("/")[-1]):
            yield word.start(), f"no such file or folder: {path}"
    for command in CARGO.finditer(words):
        for found in PACKAGE.finditer(command[0]):
            if packages and found["name"] not in packages:  # without a package here, it is one of another project
                yield command.start() + found.start("name"), f"no Cargo.toml has the package {found['name']}"


def packages_in(files):
    """Every name in a Cargo.toml or a Cargo.lock, because a cargo command can name a library too."""
    texts = [git("cat-file", "blob", number) for path, number in files.items() if re.search(r"(^|/)Cargo\.(toml|lock)$", path)]
    return {name for text in texts for name in re.findall(r"""\bname\s*=\s*["']([^"']+)""", text.decode(errors="replace"))}


def look(base, head):
    """Compares every page of a commit with what is there. Gives back the red sentences, and the other ones."""
    (files, there), (old, before) = files_of(head), files_of(base)
    texts = pages_in(files)
    reasons, red, others = left_out(files, old, {path: hashlib.sha256(text).hexdigest() for path, text in texts.items()})
    pages = {path: read_pages.read(text.decode("utf-8-sig", errors="replace")) for path, text in texts.items()}
    names, packages = {path: page.names for path, page in pages.items()}, packages_in(files)
    for path, page in pages.items():
        if path in reasons:
            others.append(f"{path} is left out: {reasons[path]}")
            continue
        try:
            texts[path].decode()
        except UnicodeDecodeError as why:
            red.append(f"{path} is no UTF-8, so nobody can read it: {why}")
        wrong = [(line, wrong_link(path, address, there, names)) for line, address in page.links]
        for line, words in page.code:
            wrong += [(line + words.count("\n", 0, place), why) for place, why in wrong_code(path, words, there, before, packages)]
        red += dict.fromkeys(f"{path}:{line}: {why}" for line, why in sorted(one for one in wrong if one[1]))
    return red, [*others, f"Pages: {len(pages) - len(reasons)} read, {len(reasons)} left out"]


def print_entries(folder, reason):
    """An entry for each page below this folder, as it has to stand in the list."""
    for path, text in pages_in(files_of("HEAD")[0]).items():
        if path.startswith(f"{folder.rstrip('/')}/"):
            texts = [json.dumps(one, ensure_ascii=False) for one in (path, hashlib.sha256(text).hexdigest(), reason)]
            print("[[record]]\npath = {}\nsha256 = {}\nreason = {}\n".format(*texts))


def show(line):
    """Prints a line as it is meant. A name in it can come from anywhere, and it brings no line, no colour and no command."""
    line = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in line)
    print(line.replace("##[", "## [").replace("::", ": :"))  # GitHub takes both for the beginning of a command


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # GitHub shows a pull request as if it were merged, so there the base is the first parent. On main the base is main itself.
    base = "HEAD^1" if os.environ.get("GITHUB_REF", "").startswith("refs/pull/") else "HEAD"
    parser.add_argument("--base", default=base, help="where the change goes")
    parser.add_argument("--entries", nargs=2, metavar=("FOLDER", "REASON"), help="only prints an entry for each page in this folder")
    given = parser.parse_args()
    red, others = [], []
    try:
        if given.entries:
            return print_entries(*given.entries)
        commit, *parents = git("rev-parse", "HEAD^{commit}", "HEAD^@").decode().split()
        show(f"Looked at: commit {commit}, parents {' and '.join(parents) or 'none'}")
        red, others = look(given.base, "HEAD")
    except Bad as why:
        red = [str(why)]
    for why in red[:MOST_LINES]:
        show(f"RED: {why}")
    if len(red) > MOST_LINES:
        show(f"... and {len(red) - MOST_LINES} more")
    for line in others:
        show(line)
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
