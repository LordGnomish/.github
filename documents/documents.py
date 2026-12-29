#!/usr/bin/env python3
"""What a document names is there.

documents.py [FOLDER] reads every .md file that git knows at HEAD under FOLDER (without FOLDER: the
whole repository) and is red when one names something that is not there: a link to a file, a
folder or a heading that git does not know, a path in `backticks` or code whose first folder is
in the repository, or a cargo command in code for a package that no Cargo.toml has. Everything is
compared with what git knows at HEAD, with the names as they are written. A record of one day
(.github/documents.toml) is not looked at, but it has to say its date (2026-12-29) in its name or
its first ten lines. The output names the file, the line and what is not there; after 100 lines
only how many more there are. The script only reads.
"""
import argparse
import os
import re
import subprocess
import sys
import tomllib
import urllib.parse

RECORDS = ".github/documents.toml"
MAX_LINES = 100
MANY = "*<> {}"               # in code, one of these stands for many
WILD = MANY.replace(" ", "")   # in a link a blank is a blank, not "many"
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
ATX = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+|$)")
DEF = re.compile(r"^ {0,3}\[([^\]]+)\]:[ \t]*(.*)$")
SPAN = re.compile(r"(`+)(.*?)\1")
INLINE = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]*>|[^)\s]+)")
REFLINK = re.compile(r"\[[^\]]*\](?:\[[^\]]*\])?")
EXTERNAL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")
CARGO = re.compile(r"\bcargo[ \t]+(?:bench|build|check|clean|doc|fetch|fix|generate|init|install|login|logout|metadata|new|package|publish|run|search|test|tree|update|vendor|verify|yank)\b", re.IGNORECASE)
PACKAGE = re.compile(r"(?<![\w-])-p(?:[ \t]*=?[ \t]*)(\S+)|--package[=\s]+(\S+)")
EDGES = "'\"`,.;:!?()[]|"  # what stands around a path and is no part of it
LINE_NO = re.compile(r"(?:#L\d+(?:-L\d+)?|:\d+(?:-\d+)?)+$", re.IGNORECASE)

def git(words, cwd, raw=False):
    """What git says. If git cannot do it, this is red with the words of git."""
    done = subprocess.run(["git", "--no-optional-locks", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *words], cwd=cwd, capture_output=True)
    if done.returncode:
        sys.exit(done.stderr.decode("utf-8", "replace").strip() or "git " + words[0] + " failed")
    return done.stdout if raw else done.stdout.decode("utf-8", "surrogateescape")

def head_text(repo, name):
    """The file at HEAD as text, or None when it is no UTF-8."""
    try:
        return git(["cat-file", "blob", "HEAD:" + name], repo.root, raw=True).decode("utf-8")
    except UnicodeDecodeError:
        return None

class Repo:
    """What git knows at HEAD, with the names as they are written."""
    def __init__(self, root, names):
        self.root, self.names = root, names
        self.files = set(names)
        self.folders = set()
        for name in names:
            parts = name.split("/")
            self.folders.update("/".join(parts[:cut]) for cut in range(1, len(parts)))
        self.anchors, self.packages = {}, set()

def line_of(text, needle):
    """The first line of the text that has the needle in it."""
    for number, line in enumerate(text.split("\n"), 1):
        if needle in line:
            return number
    return 1

def path_problem(path, repo):
    """Why this path of a [[record]] entry is wrong, or None when it is right."""
    if any(ch in path for ch in "*?["):
        return f"path = {path!r} is not one file, or one folder with / at its end, and has no star"
    if path.startswith("/") or any(p in ("", ".", "..") for p in path.removesuffix("/").split("/")):
        return f"path = {path!r} does not stand in this repository"
    if path.endswith("/"):
        if not any(name.startswith(path) for name in repo.names):
            return f"the folder {path} is not at HEAD"
    elif path not in repo.files:
        return f"{path} is no file at HEAD (a folder ends with /)"
    return None

def read_records(repo):
    """The pages that are a record of one day, and everything wrong in the list."""
    if RECORDS not in repo.files:
        return [], []
    text = head_text(repo, RECORDS)
    if text is None:
        return [], [f"{RECORDS}:1: the list is no UTF-8"]
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as why:
        return [], [f"{RECORDS}:1: the list is no toml: {why}"]
    problems = [f"{RECORDS}:{line_of(text, key)}: nobody knows {key}" for key in sorted(set(data) - {"record"})]
    entries = data.get("record", [])
    if not isinstance(entries, list):
        return [], problems + [f"{RECORDS}:1: [[record]] needs two brackets on each side"]
    records, seen = [], set()
    for entry in entries:
        line = line_of(text, str(entry.get("path"))) if isinstance(entry, dict) else 1
        if not isinstance(entry, dict) or set(entry) != {"path", "reason"}:
            problem = f"[[record]] has path and reason and nothing else, but here is {entry}"
        else:
            path, reason = entry["path"], entry["reason"]
            if not isinstance(path, str) or not path or not isinstance(reason, str) or not reason.strip():
                problem = "path and reason have to be words, and neither is empty"
            elif path in seen:
                problem = f"{path!r} is named twice"
            else:
                seen.add(path)
                problem = path_problem(path, repo)
        if problem:
            problems.append(f"{RECORDS}:{line}: {problem}")
        else:
            records.append(path)
    return records, problems

def read_packages(repo):
    """Every package name that a Cargo.toml of the repository has."""
    packages = set()
    for name in repo.names:
        if name != "Cargo.toml" and not name.endswith("/Cargo.toml"):
            continue
        text = head_text(repo, name)
        if text is not None:
            try:
                data = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                continue
            package = data.get("package")
            if isinstance(package, dict) and isinstance(package.get("name"), str):
                packages.add(package["name"])
    return packages

def is_record(name, records):
    return any(name == r or (r.endswith("/") and name.startswith(r)) for r in records)

def says_date(name, text):
    return bool(DATE.search(name) or any(DATE.search(line) for line in text.split("\n")[:10]))

def scan(text):
    """Every line with its number, and whether it is in a block of code."""
    lines, fence = [], None
    for number, line in enumerate(text.split("\n"), 1):
        if fence is None:
            opened = FENCE.match(line)
            if opened:
                fence = opened.group(1)[0]
        elif re.match(r"^ {0,3}" + re.escape(fence) + "{3,}[ \t]*$", line):
            fence = None
        lines.append((number, line, fence is not None))
    return lines

def label(text):
    return re.sub(r"\s+", " ", text).strip().lower()

def clean_dest(rest):
    """The destination of a link reference definition."""
    rest = rest.strip()
    if rest.startswith("<") and rest.endswith(">"):
        return rest[1:-1]
    return rest.split()[0] if rest.split() else ""

def find_links(line, refs):
    """Every link destination in this line: the inline kind, the picture, and the reference kind."""
    found = []
    for inline in INLINE.finditer(line):
        dest = inline.group(1)
        found.append(dest[1:-1] if dest.startswith("<") else dest)
    for ref in REFLINK.finditer(line):
        inner = ref.group(0)[1:-1]
        name = inner.split("][")[-1] if "][" in inner else inner
        if label(name) in refs:
            found.append(refs[label(name)])
    return found

def heading_text(raw):
    """The words that a heading brings, as GitHub reads them."""
    text = re.sub(r"[ \t]+#+[ \t]*$", "", raw.strip())       # the closing hashes
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)           # a picture brings no words
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)       # a link brings its words
    text = re.sub(r"\[([^\]]*)\]\[[^\]]*\]", r"\1", text)
    parts = re.split(r"(`[^`]*`)", text)                       # code brings its words, with every sign
    return "".join(part[1:-1] if part[:1] == "`" else re.sub(r"<[^>]*>|\b_+|_+\b", "", part) for part in parts)  # html and emphasis bring none

def slug(text):
    """The name that GitHub gives a heading."""
    kept = "".join(ch for ch in text.strip().lower() if ch.isalnum() or ch in " _-")
    return kept.replace(" ", "-")

def parse_page(text):
    """The headings and the findings of one page, in the order of its lines."""
    lines = scan(text)
    refs = {}
    for _, vis, fenced in lines:
        if not fenced:
            found = DEF.match(vis)
            if found:
                refs[label(found.group(1))] = clean_dest(found.group(2))
    anchors, counts, findings = [], {}, []
    for number, vis, fenced in lines:
        if fenced:
            codes = [vis]
        else:
            if DEF.match(vis):
                continue
            codes = [span.group(2) for span in SPAN.finditer(vis)]
        for code in codes:
            if CARGO.search(code):
                findings += [("cargo", number, v) for v in package_values(code)]
            findings += [("path", number, w) for w in code.split()]
        if not fenced:
            plain = SPAN.sub(lambda m: " " * len(m.group(0)), vis)
            findings += [("link", number, d) for d in find_links(plain, refs)]
            atx = ATX.match(vis)
            if atx:
                base = slug(heading_text(vis[atx.end():]))
                if base:
                    counts[base] = counts.get(base, 0) + 1
                    anchors.append(base if counts[base] == 1 else f"{base}-{counts[base] - 1}")
    return anchors, findings

def package_values(line):
    """Every package that this line of code names with -p or --package."""
    values = []
    for found in PACKAGE.finditer(line):
        value = (found.group(1) or found.group(2) or "").strip("\"'").rstrip(".,;")
        if value and not any(ch in value for ch in MANY) and "..." not in value:
            values.append(value)
    return values

def resolve(base, path):
    """The path from the root that a link target means, or None when it leads out of it."""
    if path.startswith("/"):
        path = path[1:]
    elif base:
        path = base + "/" + path
    parts = []
    for piece in path.split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(piece)
    return "/".join(parts)

def check_link(page, number, dest, base, repo, problems):
    """Red when this link names a file, a folder or a heading that is not there."""
    if EXTERNAL.match(dest) or dest.startswith("//"):
        return
    if any(ch in dest for ch in WILD) or "..." in dest:
        return
    head, _, fragment = dest.partition("#")
    path, fragment = urllib.parse.unquote(head.split("?", 1)[0]), urllib.parse.unquote(fragment)
    if path:
        target = resolve(base, path)
        if target is None:
            return  # the link leads out of the repository
        if target not in repo.files and target not in repo.folders:
            problems.append(f"{page}:{number}: no such file or folder: {target}")
            return
        if path.endswith("/") and target not in repo.folders:
            problems.append(f"{page}:{number}: no such folder: {target}")
            return
    else:
        target = page
    if fragment and not re.match(r"^L\d", fragment):
        anchors = repo.anchors.get(target)
        if anchors is not None and fragment not in anchors:
            problems.append(f"{page}:{number}: no such heading: {target}#{fragment}")

def check_path(page, number, word, repo, problems):
    """Red when a path in code is not there and its first folder is."""
    if any(ch in word for ch in MANY) or "..." in word or "://" in word or word.startswith("-"):
        return
    word = LINE_NO.sub("", word.strip(EDGES)).strip(EDGES)
    word = word.removeprefix("/").removeprefix("./")
    if "/" not in word:
        return  # a name, not a path
    if word.split("/", 1)[0] not in repo.folders:
        return  # the first folder is not there, so this is a path of another project
    path = word.rstrip("/")
    if path not in repo.files and path not in repo.folders:
        problems.append(f"{page}:{number}: no such file or folder: {path}")

def show(problems, checked, folder):
    """The problems and the colour. After MAX_LINES lines it only says how many more there are."""
    for line in problems[:MAX_LINES]:
        print((line if line.isprintable() else ascii(line)).replace("##[", "## ["))
    if len(problems) > MAX_LINES:
        print(f"... and {len(problems) - MAX_LINES} more")
    if problems:
        return 1
    if not checked:
        print(f"no .md file at HEAD in {folder}")
    else:
        print(f"{len(checked)} .md file{'s' if len(checked) != 1 else ''} at HEAD in {folder}: everything they name is there")
    return 0

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", nargs="?", default=".", help="the folder to read, from the root of the repository")
    given = parser.parse_args()
    folder = resolve("", given.folder)  # FOLDER stands from the root of the repository
    if folder is None:
        sys.exit(f"FOLDER {given.folder!r} leads out of the repository")
    root = git(["rev-parse", "--show-toplevel"], os.getcwd()).strip()
    names = [name for name in git(["ls-tree", "-r", "-z", "--name-only", "HEAD"], root).split("\0") if name]
    repo = Repo(root, names)
    records, problems = read_records(repo)
    md = [name for name in sorted(names) if name.lower().endswith(".md")]
    checked = [name for name in md if not folder or name.startswith(folder + "/")]
    record_md = {name for name in md if is_record(name, records)}
    repo.packages = read_packages(repo)
    findings = {}
    for name in md:
        if name in record_md:
            continue
        text = head_text(repo, name)
        if text is None:
            if name in checked:
                problems.append(f"{name}:1: the page is no UTF-8")
            continue
        repo.anchors[name], findings[name] = parse_page(text)
    for name in sorted(record_md):
        text = head_text(repo, name)
        if text is None or not says_date(name, text):
            problems.append(f"{name}:1: the record of one day says no date in its name or its first ten lines")
    for name in checked:
        if name not in findings:
            continue
        base = name.rsplit("/", 1)[0] if "/" in name else ""
        for kind, number, data in findings[name]:
            if kind == "link":
                check_link(name, number, data, base, repo, problems)
            elif kind == "path":
                check_path(name, number, data, repo, problems)
            elif data not in repo.packages:
                problems.append(f"{name}:{number}: no Cargo.toml has the package {data}")
    return show(problems, checked, given.folder)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
