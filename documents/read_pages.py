"""What stands in a page of Markdown: the names of its headings, its links, and its code. documents.py starts this.

It finds what GitHub finds, for the forms that stand at the top of documents.py. Every other form is read like text.
"""
import html
import re
import unicodedata
from collections import namedtuple

# The names of the headings. Then each address and each piece of code, with the number of the line where it begins.
Page = namedtuple("Page", "names links code anchors")

# A line can stand in a quotation or in a list. Then a > or the mark of an item stands in front of it.
BEGIN = r"^(?P<quoted>[ \t]*>)?[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)*"
# What nobody sees as text: a block of code, code in a line, and a comment. The one that begins first counts, so a comment in code is code.
# A block ends with at least as many signs as it began with. Code in a line can go on in the next one, but not where something new begins.
HIDDEN = re.compile(rf"""
    {BEGIN}(?P<fence>`{{3,}}(?=[^`\n]*$)|~{{3,}}).*\n(?P<block>(?:.*\n)*?)(?:(?(quoted)[ \t>]*|[ \t]*)(?P=fence)[`~]*[ \t]*$|\Z)
    | (?<![\\`])(?P<ticks>`+)(?!`)(?P<span>(?:(?!\n[ \t>]*(?:\n|```|~~~|\#|(?:[-*+]|\d+[.)])[ \t]))[\s\S])+?)(?<!`)(?P=ticks)(?!`)
    | <!--[\s\S]*?-->
""", re.VERBOSE | re.MULTILINE)
HEADING = re.compile(BEGIN + r"#{1,6}(?:[ \t]+(?P<words>.*))?$|.*?<h[1-6]\b[^<>]*>(?P<html>.*?)</h[1-6]>")
UNDERLINE = re.compile(r"[ \t>]*(?:=+|-+)[ \t]*")
ANCHOR = re.compile(r"""<[a-zA-Z][^<>]*?\s(?:id|name)\s*=\s*["']?([^\s"'<>]+)""")

WORDS = r"(?P<words>(?:\\.|[^\[\]\\]|\[(?:\\.|[^\[\]\\])*\])*)"  # between [ and ]. A [ in it has its ], as in a picture
ADDRESS = r"(?P<address><[^<>\n]*>|(?!<)(?:\\.|[^\s()\\]|\((?:\\.|[^\s()\\])*\))+)"  # a ( in it has its )
BEHIND = rf"""\(\s*{ADDRESS}(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?\s*\)"""  # with a title or without one
LINK = re.compile(rf"(?<!\\)\[(?={WORDS}\](?:{BEHIND})?)")  # it only looks ahead, so a picture in the words is found too
FURTHER_DOWN = re.compile(rf"""^[ \t>]*\[(?!\^){WORDS}\]:\s*{ADDRESS}(?:\s+["'(].*)?$""", re.MULTILINE)  # [^1] is a note at the foot
ESCAPED = re.compile(r"\\([!-/:-@\[-`{-~])")


def blank(found):
    """Blanks in the place of a match, so that everything else keeps its line."""
    return re.sub(r"[^\n]", " ", found[0])


def seen(words):
    """What GitHub shows of a part of a heading that is no code."""
    words = re.sub(r"<!--.*?-->|</?[a-zA-Z][\w-]*(?:\s[^<>]*)?/?>", "", words)
    words = re.sub(r"(?<![\w\\])(_+)(?=[^\s_])(.*?[^\s\\])\1(?!\w)", r"\2", words)  # _so_ and __so__, but not so_and_so
    return html.unescape(words)


def name_of(heading):
    """The name that GitHub gives to a heading: its letters, digits, - and _, all of them small, and a - for each blank."""
    words = re.sub(r"(^|[ \t])#+[ \t]*$", "", heading).strip()
    words = re.sub(rf"!\[{WORDS}\]{BEHIND}", "", words)  # a picture has no words
    words = re.sub(rf"\[{WORDS}\](?:{BEHIND}|\[[^\]]*\])", r"\g<words>", words)
    parts = re.split(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", words)  # text, ticks, code, text, ticks, code, text
    parts[::3] = [seen(part) for part in parts[::3]]
    text = "".join(part for number, part in enumerate(parts) if number % 3 != 1).lower()
    kinds = [(sign, unicodedata.category(sign)) for sign in text]
    return "".join(sign for sign, kind in kinds if sign in " -" or kind[0] in "LM" or kind in ("Nd", "Pc")).replace(" ", "-")


def headings(text, shown):
    """The words of each heading, in their order. shown is the same text without what is hidden in it."""
    before = []  # the lines of a paragraph, because a line of = or - below them makes a heading out of them
    for line, visible in zip(text.split("\n"), shown.split("\n")):
        if HEADING.match(visible):
            found = HEADING.match(line)
            yield found["words"] or found["html"] or ""
            before = []
        elif UNDERLINE.fullmatch(line) and visible.strip():
            if before:
                yield "\n".join(before)
            before = []
        elif visible.strip(" \t>"):
            before.append(re.sub(BEGIN, "", line))
        else:
            before = []


def read(text):
    """What stands in this page, as a Page. Generated heading names are lowercase; explicit HTML identifiers are exact."""
    text = text.replace("\r\n", "\n") + "\n"
    links, code, count = [], [], {}

    def line(place):
        return text.count("\n", 0, place) + 1

    def hide(found):
        kind = "block" if found["fence"] else "span"
        if found[kind]:
            code.append((found.start(kind), found[kind]))
        return blank(found)

    shown = HIDDEN.sub(hide, text)
    for heading in headings(text, shown):
        name = first = name_of(heading)
        while name in count:  # GitHub puts a number behind a name that is there already
            count[first] += 1
            name = f"{first}-{count[first]}"
        count[name] = 0
    names = {"top", *count}
    anchors = {html.unescape(name) for name in ANCHOR.findall(shown)}
    for found in [*LINK.finditer(shown), *FURTHER_DOWN.finditer(shown)]:
        if address := found["address"]:
            links.append((line(found.start()), html.unescape(ESCAPED.sub(r"\1", address.strip("<>")))))
    # The words of a link can name a file of another project, and only its address says which one. So code in them is left out.
    inside = [found.span("words") for found in LINK.finditer(shown)]
    code = [(line(place), words) for place, words in code if not any(first <= place < last for first, last in inside)]
    return Page(names, sorted(links), code, anchors)
