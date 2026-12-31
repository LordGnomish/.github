"""What does algorithms.py look at? The commit and its base, what nobody can read, and keys. Each test makes a small repository with git."""
import base64
import hashlib

from test_algorithms import LIST, UNKNOWN, Repository
from test_algorithms_list import PROTECTED, entry, unread

PROTECTION = f'files = ["{LIST}"]\n'
NOT_NAMED = f"{PROTECTED} does not name {LIST}. Put it into files there, so that a new entry needs two pull requests"
NOT_YET = (f"{LIST} has changed, and {PROTECTED} of the base does not name it. First put it into files there, "
           "in a pull request that leaves the list as it is")


class TheCommit(Repository):
    def pull_request(self, base, head):
        """main gets the files of base, a branch out of it those of head. HEAD is both together, as GitHub does it for a pull request."""
        self.commit(base)
        self.git("switch", "-q", "-c", "work")
        self.commit(head)
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "both together", "work")
        self.git("branch", "-q", "-D", "work")
        return self.start()[:2]

    def test_the_first_line(self):
        self.commit({"a.rs": "x"})
        self.git("commit", "-q", "--amend", "-m", "a change\n\nparent 1234")  # what the message says is no parent
        first = f"Looked at: commit {self.git('rev-parse', 'HEAD')}, tree {self.git('rev-parse', 'HEAD^{tree}')}, parents none"
        self.assertEqual(self.said()[1][0], first)
        self.pull_request({}, {"a.rs": "y"})
        commit, tree, *parents = self.git("rev-parse", "HEAD", "HEAD^{tree}", "HEAD^1", "HEAD^2").split()
        self.assertEqual(self.said()[1][0], f"Looked at: commit {commit}, tree {tree}, parents {parents[0]} and {parents[1]}")

    def test_the_first_list(self):
        """It comes in together with its protection, and not without it."""
        self.assertEqual(self.pull_request({"a.rs": "RSA"}, {LIST: entry("a.rs", "RSA"), PROTECTED: PROTECTION}), (0, []))
        self.assertEqual(self.pull_request({LIST: None, PROTECTED: None}, {LIST: entry("a.rs", "RSA")}), (1, [NOT_NAMED]))
        self.assertEqual(self.pull_request({"a.rs": "x", LIST: None}, {LIST: ""}), (1, [NOT_NAMED]))  # also when nothing stands in it

    def test_a_list_that_the_base_does_not_protect(self):
        base = {"a.rs": "RSA", LIST: entry("a.rs", "RSA"), PROTECTED: None}
        change = {"a.rs": "RSA RSA", LIST: entry("a.rs", "RSA", count=2)}
        self.assertEqual(self.pull_request(base, {**change, PROTECTED: PROTECTION}), (1, [NOT_YET]))
        self.assertEqual(self.pull_request(base, change), (1, [NOT_YET, NOT_NAMED]))
        self.assertEqual(self.pull_request(base, {PROTECTED: PROTECTION}), (0, []))  # so it can be repaired
        self.assertEqual(self.pull_request({}, change), (0, []))  # whether somebody has announced it is what gates looks at

    def test_a_line_in_files_that_the_head_takes_away(self):
        base = {"a.rs": "RSA", LIST: entry("a.rs", "RSA"), PROTECTED: PROTECTION}
        self.assertEqual(self.pull_request(base, {PROTECTED: "files = []\n"}), (1, [NOT_NAMED]))
        self.assertEqual(self.pull_request(base, {PROTECTED: None}), (1, [NOT_NAMED]))

    def test_a_history_that_was_cut_off(self):
        self.commit({"a.rs": "x"})
        self.commit({"a.rs": "y"})
        for depth in "2", "1":
            place = self.repo / f"clone-{depth}"
            self.git("clone", "-q", "--depth", depth, f"file://{self.repo}", str(place))
            code, lines = self.said(place)
            end = "Looked at 1 files." if depth == "2" else "RED: git ls-tree does not work: "
            self.assertEqual((code, lines[-1][:len(end)]), (int(depth == "1"), end))

    def test_what_git_replace_has_put_there_does_not_count(self):
        self.commit({"a.rs": "RSA", "b.rs": "x"})
        self.git("replace", self.git("rev-parse", "HEAD:a.rs"), self.git("rev-parse", "HEAD:b.rs"))
        self.assertEqual(self.start()[1], [f"a.rs:1 {UNKNOWN.format('RSA')}"])

    def test_no_commit_at_all(self):
        code, lines = self.said()
        self.assertEqual((code, len(lines), lines[0][:33]), (1, 1, "RED: git rev-parse does not work:"))


class NobodyCanRead(Repository):
    BIG = b"x\n" * 2_500_001
    THINGS = {"big.json": ("a file of more than 5 MB", BIG), "link.md": ("a link", b"a.rs"),
              "other": ("a repository of its own", b"1" * 40), "zero.c": ("a file with a zero byte", b"RSA\0")}

    def setUp(self):
        super().setUp()
        (self.repo / "link.md").symlink_to("a.rs")
        (self.repo / "other").mkdir()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},other")
        self.commit({"a.rs": "x", "zero.c": b"RSA\0", "big.json": self.BIG, "not-too-big.json": self.BIG[2:]})

    def red(self, *paths):
        return [f"{path} is {self.THINGS[path][0]}, so nobody can read it here. {LIST} needs an [[unread]] for it with the sha256 "
                + hashlib.sha256(self.THINGS[path][1]).hexdigest() for path in paths]

    def test_it_is_red(self):
        self.assertEqual(self.start()[:2], (1, self.red("big.json", "link.md", "other", "zero.c")))

    def test_an_entry_for_each_of_them(self):
        entries = {path: unread(path, hashlib.sha256(raw).hexdigest()) for path, (_, raw) in self.THINGS.items()}
        self.commit({LIST: "".join(entries.values()), PROTECTED: PROTECTION})
        lines = [f"{path} is not read, with a reason: It is a picture." for path in entries]
        self.assertEqual(self.start(), (0, [], [*lines, "Looked at 2 files. 0 of them name such a kind of key"]))
        self.commit({"zero.c": b"DSA\0"})  # another content is another file
        self.assertEqual(self.start()[1], [line.replace(line[-64:], hashlib.sha256(b"DSA\0").hexdigest()) for line in self.red("zero.c")])
        self.commit({"zero.c": "DSA", "big.json": None})
        gone = [f"{LIST}: {path} does not need its [[unread]] any more. Delete it there" for path in ("big.json", "zero.c")]
        self.assertEqual(self.start()[1], [*gone, f"zero.c:1 {UNKNOWN.format('DSA')}"])


class Keys(Repository):
    """A key or a certificate is a find in every folder. These here are none: only the numbers that name a kind stand in them."""
    EC = "06072a8648ce3d0201"
    KINDS = {"06092a864886f70d010101": {"RSA"}, "06092a864886f70d01010b": {"RSA"}, "06072a8648ce380401": {"DSA"},
             f"{EC}06082a8648ce3d030107": {"P-256"}, f"{EC}06052b81040022": {"P-384"}, f"{EC}06052b81040023": {"P-521"},
             f"{EC}06052b8104000a": {"secp256k1"}, f"{EC}06082a8648ce3d03010706082a8648ce3d040302": {"P-256", "ECDSA"},
             "06032b656e": {"X25519"}, "06032b656f": {"X448"}, "06032b6570": {"Ed25519"}, "06032b6571": {"Ed448"},
             "06092a864886f70d010301": {"Diffie-Hellman"}, "0609608648016503040312": {"a key"}, EC: {"a key"}, "": {"a key"}}

    def block(self, label, inside=b""):
        return f"-----BEGIN {label}-----\n{base64.b64encode(inside).decode()}\n-----END {label}-----\n"

    def test_the_numbers_of_each_kind(self):
        self.finds({f"tests/{number}.pem": (self.block("PUBLIC KEY", bytes.fromhex(one)), kinds)
                    for number, (one, kinds) in enumerate(self.KINDS.items())})

    def test_each_ending_and_each_folder(self):
        raw = bytes.fromhex("300506032b6570") + b"\0"
        paths = "a.pem docs/a.DER test/a.key fixtures/a.crt e2e/a.cer a.p12 tests/b/a.pfx __tests__/a.p8 testdata/a.pub".split()
        self.finds(dict.fromkeys(paths, (raw, {"Ed25519"})) | {"a.json": ("300506032b6570", [])})

    def test_a_key_by_its_first_line(self):
        ssh = self.block("OPENSSH PRIVATE KEY", b"openssh-key-v1\0\0\0\0\x13ecdsa-sha2-nistp256\0")
        self.finds({"tests/id": (ssh, {"ECDSA", "P-256"}), "README.md": ("\n" + self.block("RSA PRIVATE KEY"), {"RSA"}),
                    "tests/a.py": (self.block("CERTIFICATE", b"no number"), {"a key"}), "b.pub": ("ssh-ed25519 AAAA", {"Ed25519"}),
                    "tests/b.py": ('KEY = """' + self.block("RSA PRIVATE KEY") + '"""\n', []), "c.key": ("", {"a key"}),
                    "no-base64.pem": ("-----BEGIN CERTIFICATE-----\nabcde\n-----END CERTIFICATE-----\n", {"a key"})})

    def test_the_count_of_a_key(self):
        """Each block counts once for its kind, so a chain of two certificates has two."""
        chain = "a chain\n" + 2 * self.block("CERTIFICATE", bytes.fromhex("06032b657006032b6570")) + self.block("CERTIFICATE")
        self.commit({"tests/chain.pem": chain, PROTECTED: PROTECTION, LIST: entry("tests/chain.pem", "Ed25519", "a key")})
        red = f"tests/chain.pem names Ed25519 2 times, and {LIST} says 1. It stands in the lines 2, 5"
        self.assertEqual(self.start()[:2], (1, [red]))
        self.commit({LIST: entry("tests/chain.pem", "Ed25519", count=2) + entry("tests/chain.pem", "a key")})
        self.assertEqual(self.start()[:2], (0, []))
