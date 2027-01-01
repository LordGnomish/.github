"""Does algorithms.py know which place has an entry that counts, and which day is over? Each test makes a small repository with git."""
import datetime
import hashlib
import json
import textwrap

from test_algorithms import HERE, LIST, Repository

PROTECTED = ".github/protected.toml"
UNKNOWN = f"a.rs:1 names RSA, and {LIST} does not say why"  # the red sentence for an a.rs with this name, when no entry counts


def day(days):
    """The day that is so many days away from today. Today is the one of UTC, wherever this runs."""
    return datetime.datetime.now(datetime.UTC).date() + datetime.timedelta(days=days)


def entry(file, *names, count=1, look_again=100, ends=200, **more):
    """One entry of the list. The two days are given as a number of days from today. more changes or adds a field, as TOML: owner='" "'."""
    fields = {"path": f'"{file}"', "names": str(list(names)), "count": count, "for": '"sign"', "reason": '"It has to be."',
              "owner": '"architect"', "look_again": day(look_again), "ends": day(ends)} | more
    return "[[place]]\n" + "".join(f"{name} = {value}\n" for name, value in fields.items()) + "\n"


def unread(path, sha256, reason="It is a picture."):
    """One entry for something that nobody can read."""
    return f'[[unread]]\npath = "{path}"\nsha256 = "{sha256}"\nreason = "{reason}"\n'


class TheList(Repository):
    def setUp(self):
        super().setUp()
        self.commit({PROTECTED: f'files = ["{LIST}"]\n'})

    def entry_line(self, file, names, use, ends):
        return f"{file}: {', '.join(names)}, for: {use}, until {day(ends)}"

    def count_line(self, files, named):
        return f"Looked at {files} files. {named} of them name such a kind of key"

    def test_one_entry_for_two_names(self):
        names = ["RSA", "P-256"]
        self.commit({"a.rs": "RSA P-256\nP-256 RSA\n", LIST: entry("a.rs", *names, count=2)})
        code, red, other = self.start()
        self.assertEqual((code, red), (0, []))
        self.assertEqual(other, [self.entry_line("a.rs", names, "sign", 200), self.count_line(1, 1)])

    def test_name_without_entry(self):
        self.commit({"a.rs": "let x = 1;\nP-256\nRSA P-256\n", LIST: entry("a.rs", "RSA")})
        code, red, _ = self.start()
        self.assertEqual(code, 1)
        self.assertEqual(red, [f"a.rs:2 names P-256, and {LIST} does not say why"])

    def test_an_entry_for_another_file(self):
        self.commit({"a.rs": "RSA\n", "b.rs": "RSA\n", LIST: entry("b.rs", "RSA")})
        self.assertEqual(self.start()[:2], (1, [UNKNOWN]))

    def test_entry_without_place(self):
        gone_name = f"{LIST}: P-256 does not stand in a.rs any more. Delete it there"
        gone_file = f"{LIST}: RSA does not stand in b.rs any more. Delete it there"
        cases = [
            ("one name gone", {"a.rs": "RSA\n", LIST: entry("a.rs", "RSA", "P-256")}, [gone_name]),
            ("file gone", {"a.rs": "let x = 1;\n", LIST: entry("b.rs", "RSA")}, [gone_file]),
        ]
        for case, files, want in cases:
            with self.subTest(case):
                self.commit(files)
                code, red, _ = self.start()
                self.assertEqual(code, 1)
                self.assertEqual(red, want)

    def test_days(self):
        look_yesterday = f"LOOK AGAIN: RSA in a.rs, since {day(-1)}. architect answers for it"
        ended = f"{LIST}: the time of RSA in a.rs has ended on {day(-1)}"
        too_long = f"{LIST}: the time of RSA in a.rs is longer than 400 days"
        cases = [
            ("both today", {"look_again": 0, "ends": 0}, [], 0, None),
            ("look again yesterday", {"look_again": -1, "ends": 200}, [], 0, look_yesterday),
            ("ends yesterday", {"look_again": -2, "ends": -1}, [ended], 1, None),
            ("ends in 400 days", {"look_again": 100, "ends": 400}, [], 0, None),
            ("ends in 401 days", {"look_again": 100, "ends": 401}, [too_long], 1, None),
        ]
        for case, more, want_red, want_code, want_look in cases:
            with self.subTest(case):
                self.commit({"a.rs": "RSA\n", LIST: entry("a.rs", "RSA", **more)})
                code, red, other = self.start()
                self.assertEqual((code, red), (want_code, want_red))
                lines = [self.entry_line("a.rs", ["RSA"], "sign", more["ends"]), self.count_line(1, 1)]
                self.assertEqual(other, [want_look, f"::warning file=a.rs::{want_look}", *lines] if want_look else lines)

    def test_an_entry_writes_no_command_for_github(self):
        path = "::error file=a,b::50%\n\r##[error].rs"
        self.commit({path: "RSA\n", LIST: entry("", "RSA", look_again=-1, path=json.dumps(path))})
        name = r": :error file=a,b: :50%\n\r## [error].rs"
        look = f"LOOK AGAIN: RSA in {name}, since {day(-1)}. architect answers for it"
        # Only in the name of the file is a line end %0A, because GitHub has to find this file. The sentence has none.
        warning = f"::warning file=%3A%3Aerror file=a%2Cb%3A%3A50%25%0A%0D##[error].rs::{look.replace('%', '%25')}"
        self.assertEqual(self.start(), (0, [], [look, warning, self.entry_line(name, ["RSA"], "sign", 200), self.count_line(1, 1)]))

    def test_a_list_that_nobody_protects(self):
        sentence = f"{PROTECTED} does not name {LIST}. Put it into files there, so that a new entry needs two pull requests"
        cases = [
            ("no file", None),
            ("nothing in it", ""),
            ("another file", 'files = ["a.rs"]\n'),
            ("files is a text", f'files = "{LIST}"\n'),
            ("files belongs to a change", f'[[change]]\npath = "{LIST}"\nfiles = ["{LIST}"]\n'),
            ("no toml", f'files = ["{LIST}"\n'),
        ]
        for case, text in cases:
            with self.subTest(case):
                self.commit({"a.rs": "RSA\n", LIST: entry("a.rs", "RSA"), PROTECTED: text})
                self.assertEqual(self.start()[:2], (1, [sentence]))

    def test_the_reason_of_an_announced_entry(self):
        change = f'[[change]]\npath = "{LIST}"\nreason = "It makes an RSA certificate."\n'
        self.commit({"a.rs": "let x = 1;\n", PROTECTED: f'files = ["{LIST}"]\n{change}'})
        self.assertEqual(self.start(), (0, [], [self.count_line(1, 0)]))

    def test_same_name_for_two_purposes(self):
        first = entry("a.rs", "RSA")
        second = entry("a.rs", "RSA", count=2, **{"for": '"agree"'})
        self.commit({"a.rs": "RSA RSA\nRSA\n", LIST: first + second})
        code, red, other = self.start()
        self.assertEqual((code, red), (0, []))
        want = [self.entry_line("a.rs", ["RSA"], "sign", 200), self.entry_line("a.rs", ["RSA"], "agree", 200), self.count_line(1, 1)]
        self.assertEqual(other, want)

    def test_every_purpose_and_every_role(self):
        uses = "agree", "sign", "check an old signature", "keep a file closed", "a device decides", "only the name"
        pairs = [*((use, "owner") for use in uses), *(("sign", role) for role in ("architect", "platform", "auditor"))]
        files = {f"{number}.rs": "RSA\n" for number in range(len(pairs))}
        entries = [entry(f"{number}.rs", "RSA", owner=f'"{role}"', **{"for": f'"{use}"'}) for number, (use, role) in enumerate(pairs)]
        self.commit(files | {LIST: "".join(entries)})
        self.assertEqual(self.start()[:2], (0, []))

    def test_the_count(self):
        first_twenty = ", ".join(str(line) for line in range(1, 21))
        for text, count, red in (
            ("RSA\nx\nRSA", 2, []),
            ("RSA\nx\nRSA", 1, [f"a.rs names RSA 2 times, and {LIST} says 1. It stands in the lines 1, 3"]),
            ("RSA // RSA", 2, [f"a.rs names RSA 1 times, and {LIST} says 2. It stands in the lines 1"]),
            ("RSA\n" * 21, 9, [f"a.rs names RSA 21 times, and {LIST} says 9. It stands in the lines {first_twenty} and more"]),
        ):
            with self.subTest(text=text, count=count):
                self.commit({"a.rs": text, LIST: entry("a.rs", "RSA", count=count)})
                self.assertEqual(self.start()[:2], (int(bool(red)), red))

    def test_something_else_in_the_file_changes(self):
        """The entry stays right. That also means: when one use takes the place of another one, only the reviewer can see it."""
        for text in "check(RSA)\n", "x\n\ncheck(RSA)\n", "sign(RSA)\n":
            self.commit({"a.rs": text, LIST: entry("a.rs", "RSA")})
            self.assertEqual(self.start()[:2], (0, []))

    def test_a_pair_and_its_old_half_alone(self):
        pair, alone = entry("a.rs", "X25519", **{"for": '"beside a new kind"'}), entry("a.rs", "X25519", **{"for": '"agree"'})
        beside = [f"{LIST}: X25519 beside a new kind does not stand in a.rs any more. Delete it there", UNKNOWN.replace("RSA", "X25519")]
        other = [f"{LIST}: X25519 does not stand in a.rs any more. Delete it there", UNKNOWN.replace("RSA", "X25519 beside a new kind")]
        for text, entries, red in (
            ("X25519MLKEM768", pair, []), ("X25519", alone, []), ("X25519MLKEM768:X25519", pair + alone, []),
            # The new kind goes away and the count stays the same: this must not be quiet.
            ("X25519", pair, beside), ("X25519MLKEM768", alone, other),
        ):
            with self.subTest(text=text, red=red):
                self.commit({"a.rs": text, LIST: entries})
                self.assertEqual(self.start()[:2], (int(bool(red)), red))

    def test_list_not_right(self):
        good = entry("a.rs", "RSA")
        cases = [
            ("no toml", "not toml"),
            ("another table", good.replace("[[place]]", "[place]", 1)),
            ("another table with nothing in it", "[place]\n"),
            ("one more table", good + "[[hole]]\n"),
            ("field less", "\n".join(line for line in good.splitlines() if not line.startswith("reason = "))),
            ("field more", entry("a.rs", "RSA", extra='"x"')),
            ("day is a number", good.replace(str(day(100)), "100")),
            ("day is a text", good.replace(str(day(200)), f'"{day(200)}"')),
            ("day is a time", good.replace(str(day(100)), f"{day(100)}T00:00:00")),
            ("blank path", entry("a.rs", "RSA", path='" "')),
            ("blank reason", entry("a.rs", "RSA", reason='""')),
            ("blank owner", entry("a.rs", "RSA", owner='"   "')),
            ("names empty", entry("a.rs")),
            ("names is a text", entry("a.rs", names='"RSA"')),
            ("name not in the list", entry("a.rs", "rsa")),
            ("wrong for", entry("a.rs", "RSA", **{"for": '"wrong"'})),
            ("unread twice", good + 2 * unread("a.bin", "x")),
            ("unread without a reason", good + unread("a.bin", "x", reason=" ")),
            ("unread with an owner", good + unread("a.bin", "x") + 'owner = "architect"\n'),
            ("no count", good.replace("count = 1\n", "")),
            ("count is 0", entry("a.rs", "RSA", count=0)),
            ("count is a text", entry("a.rs", "RSA", count='"1"')),
            ("count is true", entry("a.rs", "RSA", count="true")),
            ("owner is no role", entry("a.rs", "RSA", owner='"somebody"')),
            ("look again after ends", entry("a.rs", "RSA", look_again=200, ends=199)),
            ("same name twice for one purpose", good + good),
            ("same name twice in one entry", entry("a.rs", "RSA", "RSA")),
        ]
        for case, bad in cases:
            with self.subTest(case):
                self.commit({"a.rs": "RSA\n", LIST: bad})
                code, red, other = self.start()
                self.assertEqual(code, 1)
                self.assertEqual(len(red), 2)
                self.assertIn(UNKNOWN, red)
                self.assertTrue(any(line.startswith(f"{LIST} is not right: ") for line in red))
                self.assertEqual(other, [self.count_line(1, 1)])

    def test_a_list_that_is_not_right_is_red_by_itself(self):
        for raw in b"not toml", b"# \xff":
            with self.subTest(raw):
                self.commit({"a.rs": "let x = 1;\n", LIST: ""})
                (self.repo / LIST).write_bytes(raw)
                self.commit({})
                code, red, _ = self.start()
                self.assertEqual((code, len(red)), (1, 1))

    def test_without_list_and_empty_list(self):
        cases = [
            ("no list", {"a.rs": "RSA\n", LIST: None}, 1, [UNKNOWN], [self.count_line(1, 1)]),
            ("empty list", {"a.rs": "let x = 1;\n", LIST: ""}, 0, [], [self.count_line(1, 0)]),
        ]
        for case, files, want_code, want_red, want_other in cases:
            with self.subTest(case):
                self.commit(files)
                code, red, other = self.start()
                self.assertEqual((code, red, other), (want_code, want_red, want_other))

    def test_a_list_that_is_only_in_the_folder(self):
        self.commit({"a.rs": "RSA\n"})
        (self.repo / LIST).write_text(entry("a.rs", "RSA"))
        self.assertEqual(self.start(), (1, [UNKNOWN], [self.count_line(1, 1)]))

    def test_both_examples_at_the_top_of_the_program(self):
        text = (HERE / "algorithms.py").read_text()
        example = textwrap.dedent(text[text.index("    [[place]]"):text.index("\n\n.github/protected.toml has")])
        example = example.replace("2027-06-30", str(day(1))).replace("2027-12-31", str(day(2)))
        example = example.replace('"..."', f'"{hashlib.sha256(bytes(4)).hexdigest()}"')
        self.commit({"src/door.rs": "ES256 P256\n", "page/icon.ico": bytes(4), LIST: example})
        self.assertEqual(self.start()[:2], (0, []))

    def test_today_is_the_one_of_utc(self):
        """At every hour one of these two places has another day: the one is 14 hours before UTC, and the other one 12 hours behind it."""
        for ends, code in (0, 0), (-1, 1):
            self.commit({"a.rs": "RSA\n", LIST: entry("a.rs", "RSA", look_again=-1, ends=ends)})
            for place in "AAA-14", "BBB+12":
                self.assertEqual(self.said(TZ=place)[0], code, (ends, place))

    def test_the_order_of_the_lines(self):
        self.commit({"a.rs": "RSA\n", "b.rs": "DSA\n", "c.md": "", LIST: entry("a.rs", "RSA", look_again=-1)})
        self.assertEqual([line.split(" ")[0] for line in self.said()[1]], ["Looked", "RED:", "LOOK", "::warning", "a.rs:", "Not", "Looked"])
