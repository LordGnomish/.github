"""Does read_pages.py find what GitHub finds? Every page here is invented. GitHub has shown each one, and that is what is expected.
Only the code in the words of a link is left out on purpose."""
import unittest

import read_pages


class Case(unittest.TestCase):
    def names(self, table):
        """Each page has exactly these names, and top."""
        for page, names in table.items():
            with self.subTest(page):
                self.assertEqual(read_pages.read(page).names, {"top", *names.split()})

    def links(self, table):
        """Each page has exactly these addresses, each with its line in front."""
        for page, links in table.items():
            with self.subTest(page):
                self.assertEqual([f"{line} {address}" for line, address in read_pages.read(page).links], links)

    def code(self, table):
        """Each page has exactly these pieces of code, each with the line where it begins."""
        for page, code in table.items():
            with self.subTest(page):
                self.assertEqual(read_pages.read(page).code, code)


class TheNames(Case):
    def test_a_line_that_is_a_heading(self):
        self.names({
            "# One\ntext\n###### Six\n  ## Two ##\n#\tA tab": "one six two a-tab",
            "#One\n####### Seven\n\\# Three\n#5 is a number\n    text # Four": "",
            "> ## In a quotation\n\n- # In a list\n\n1. ### In another list": "in-a-quotation in-a-list in-another-list",
            "# With other ends of lines\r\ntext\r\n": "with-other-ends-of-lines",
        })

    def test_a_line_below_a_paragraph(self):
        self.names({
            "One\n===\n\nTwo\n-\ntext\n\n---\n\ntext\n# Three\n---\n": "one two three",
            "> Two\n> words\n> ===\n\ntext\n- `a`\n": "twowords",
        })

    def test_what_is_left_of_the_words(self):
        self.names({
            "# What's new in 2026? (A-B & C)": "whats-new-in-2026-a-b--c",
            "# `__init__.py` and __all__ of _it_, but so_and_so, a_b_ ``a ` b``": "__init__py-and-all-of-it-but-so_and_so-a_b_-a--b",
            '# The [first `guide`](a.md "Title") and [the second][2] and [3]\n\n[2]: b.md': "the-first-guide-and-the-second-and-3",
            "# ![A picture](a.png) A name ![Another one](b.png)": "-a-name-",
            "# <b>Bold</b> &amp; \\_plain_ <!-- no --> `<code>`": "bold--_plain_--code",
            "# ÜBER İzmir, ½ and ²": "über-i̇zmir--and-",
        })

    def test_one_name_twice(self):
        self.names({"# A\n# B\n# A\n# `a`\n# A 1\n# A-1": "a b a-1 a-2 a-1-1 a-1-2", "# A\n# A 1\n# A": "a a-1 a-2"})

    def test_names_in_html(self):
        self.names({
            '<a name="One"></a> <a class="x" id=two></a>\n\n<h2 id="three">Four</h2>\n\ntext <h3>Five</h3>': "four five",
            "`<a name=\"one\">` <!-- <a name='two'> -->": "",
        })

    def test_exact_html_ids(self):
        page = read_pages.read('<a id="One"></a><a name="two"></a><a id="L7suffix"></a>')
        self.assertEqual(page.anchors, {"One", "two", "L7suffix"})
        self.assertEqual(page.names, {"top"})

    def test_no_heading(self):
        self.names({"```\n# One\n```\n\n<!--\n# Two\n-->\n\n`a\n# b`\n": "b"})


class TheLinks(Case):
    def test_a_link(self):
        self.links({
            "[a](b.md) and [c]( d.md )\n[e](f.md#g)": ["1 b.md", "1 d.md", "2 f.md#g"],
            "[a](b.md \"t\") [c](d.md 't') [e](f.md (t))": ["1 b.md", "1 d.md", "1 f.md"],
            "[a](<b c.md>) [d](e%20f.md)": ["1 b c.md", "1 e%20f.md"],
            "[a](b_(1).md) [c](d\\_e.md) [f](g&amp;h.md)": ["1 b_(1).md", "1 d_e.md", "1 g&h.md"],
            "[a [b] c](d.md) [e\\]](f.md) [g\nh](i.md)": ["1 d.md", "1 f.md", "1 i.md"],
            "text\n\n| [a](b.md) | > [c](d.md) |": ["3 b.md", "3 d.md"],
        })

    def test_a_picture(self):
        self.links({"![a](b.png)\n[![c](d.png)](e.md)": ["1 b.png", "2 d.png", "2 e.md"]})

    def test_an_address_further_down(self):
        self.links({
            "[a][b] and [c]\n\n[b]: d.md\n [c]: <e f.md> 'title'\n": ["3 d.md", "4 e f.md"],
            "a[^1]\n\n[^1]: word\n\n[b]: two words\n": [],
        })

    def test_no_link(self):
        self.links({
            "\\[a](b.md) \\[c\\](d.md) [e] (f.md) [g](h i.md) [j]() [k](l.md": [],
            "`[a](b.md)` ``[c](d.md) ` e`` <!-- [f](g.md)\n[h](i.md) -->": [],
            "```\n[a](b.md)\n```\n[c](d.md)": ["4 d.md"],
        })


class TheCode(Case):
    def test_code_in_a_line(self):
        self.code({
            "`a` ``b ` c``\n`d`": [(1, "a"), (1, "b ` c"), (2, "d")],
            "`a\nb` \\`c`": [(1, "a\nb")],
            "a ` b\n\n`c`\n- ` d\n- `e`\n` f\n# `g`": [(3, "c"), (5, "e"), (7, "g")],
            "`<!--` `a` --> <!-- `b` -->": [(1, "<!--"), (1, "a")],
            "``a` b": [],
            "`a`` b": [],
        })

    def test_a_block_of_code(self):
        self.code({
            "```sh\na\n\nb\n```\n`c`": [(2, "a\n\nb\n"), (6, "c")],
            "````\n```\na\n````` \n~~~ a`b\n```\n~~~\n": [(2, "```\na\n"), (6, "```\n")],
            "- ```\n  a\n  ```\n\n> ~~~\n> b\n> ~~~\n\n`c`": [(2, "  a\n"), (6, "> b\n"), (9, "c")],
            "```\n> ```\n```\n`a`": [(2, "> ```\n"), (4, "a")],
            "```a``` `b`\n```\n``` c": [(1, "a"), (1, "b"), (3, "``` c\n")],
            "```\r\na\r\n```\r\n`b`": [(2, "a\n"), (4, "b")],
        })

    def test_code_in_the_words_of_a_link(self):
        self.code({"[`a` b](c.md) [`d`][e] `f` [![`g`](h.png)](i.md)": [(1, "f")]})


if __name__ == "__main__":
    unittest.main()
