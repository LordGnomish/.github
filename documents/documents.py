#!/usr/bin/env python3
"""Is everything there that a page links to? It reads every page (.md) that git has in HEAD, and compares it with HEAD. It only reads.

Red is a page with a link to something that is not there. These forms are read: a link [words](address), a picture ![words](address),
and an address that stands further down, [words]: address. The file or the folder has to be there. With #some-words behind it, a
heading with this name has to be there too. A heading begins with #, or a line of = or - stands below it, and GitHub gives it its
name. In html, <h2>words</h2> in one line, an id and a name count.

Not read is an address in html. What stands in `code` or in a block of code between lines of ``` or ~~~ is no link, but code that
only has four blanks in front of it is taken for text. Left alone is what nobody can know here: an address in the web, one that
leads out of the repository, and one with * < > { } $ or ... in it, because it stands for many.
"""
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from posixpath import dirname, join, normpath
from urllib.parse import unquote

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import read_pages

MOST_LINES = 100
WEB = re.compile(r"[a-zA-Z][\w+.-]*:|//")
MANY = re.compile(r"[*<>{}$]|\.\.\.")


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


def look(head):
    """Compares every page of a commit with what is there. Gives back the red sentences, and the other ones."""
    files, there = files_of(head)
    texts, red = pages_in(files), []
    pages = {path: read_pages.read(text.decode("utf-8-sig", errors="replace")) for path, text in texts.items()}
    names = {path: page.names for path, page in pages.items()}
    for path, page in pages.items():
        try:
            texts[path].decode()
        except UnicodeDecodeError as why:
            red.append(f"{path} is no UTF-8, so nobody can read it: {why}")
        wrong = [(line, wrong_link(path, address, there, names)) for line, address in page.links]
        red += dict.fromkeys(f"{path}:{line}: {why}" for line, why in sorted(one for one in wrong if one[1]))
    return red, [f"Pages: {len(pages)} read"]


def show(line):
    """Prints a line as it is meant. A name in it can come from anywhere, and it brings no line, no colour and no command."""
    line = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in line)
    print(line.replace("##[", "## [").replace("::", ": :"))  # GitHub takes both for the beginning of a command


def main():
    red, others = [], []
    try:
        commit, *parents = git("rev-parse", "HEAD^{commit}", "HEAD^@").decode().split()
        show(f"Looked at: commit {commit}, parents {' and '.join(parents) or 'none'}")
        red, others = look("HEAD")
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
