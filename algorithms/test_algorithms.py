"""Does algorithms.py find every name of an old kind of key, and nothing else? Each test makes a small repository with git."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no name.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
LIST = ".github/algorithms.toml"
UNKNOWN = f"names {{}}, and {LIST} does not say why"
BESIDE = "X25519 beside a new kind"


class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        return subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        """A dict of names and texts or bytes in a new commit. None takes a file away."""
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            if text is not None:
                path.write_bytes(text if isinstance(text, bytes) else text.encode())
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def said(self, place=None, **more):
        """Starts the check, here or in another place, perhaps with more variables. Gives back how it ends, and every line that it says."""
        command = [sys.executable, "-I", HERE / "algorithms.py"]
        place, variables = place or self.repo, ENVIRONMENT | more
        done = subprocess.run(command, cwd=place, env=variables, capture_output=True, text=True, timeout=60, check=False)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, done.stdout.splitlines()

    def start(self):
        """How the check ends, the sorted red sentences without "RED: ", and the other lines but the first one, which names the commit."""
        code, (first, *lines) = self.said()
        self.assertRegex(first, "^Looked at: commit [0-9a-f]{40}, tree [0-9a-f]{40}, parents ")
        red = sorted(line.removeprefix("RED: ") for line in lines if line.startswith("RED: "))
        return code, red, [line for line in lines if not line.startswith("RED: ")]

    def finds(self, files):
        """files is a dict: a path, and a pair of its text and of the names that have to be found in it. All go into one commit.

        Exactly these places are red, whatever their line is."""
        self.commit({path: text for path, (text, _) in files.items()})
        _, red, _ = self.start()
        wanted = {(path, UNKNOWN.format(name)) for path, (_, names) in files.items() for name in names}
        self.assertEqual({(line.split(":")[0], line.partition(" ")[2]) for line in red}, wanted)


class Names(Repository):
    ALL = {"P-256", "P-384", "P-521", "secp256r1", "secp384r1",
           "secp521r1", "secp256k1", "prime256v1", "Curve25519", "X25519",
           "X448", "Ed25519", "Ed448", "ES256", "ES384", "ES512", "RS256",
           "RS384", "RS512", "PS256", "PS384", "PS512", "RSA", "DSA",
           "ECDSA", "EdDSA", "ECDH", "ECDHE", "Diffie-Hellman"}

    def test_all_names_once(self):
        # Each one in a file of its own: EdDSA has the letters of DSA in it, and does not name it.
        self.finds({f"{number}.json": (name, {name}) for number, name in enumerate(self.ALL)})

    def test_all_names_in_small_letters(self):
        self.finds({f"{number}.json": (name.lower(), {name}) for number, name in enumerate(self.ALL)})

    def test_hyphen_variants(self):
        self.finds({"one.json": ("p256 P_384 diffie_hellman", {"P-256", "P-384", "Diffie-Hellman"}),
                    "two.json": ("DiffieHellman", {"Diffie-Hellman"})})

    def test_whole_words_count(self):
        self.finds({"w1.json": ("ECDSA_P256_SHA256 id_rsa ssh-ed25519", {"ECDSA", "P-256", "RSA", "Ed25519"}),
                    "w2.json": ("rsa:2048 ECDSACurve::SECP256R1", {"RSA", "ECDSA", "secp256r1"}),
                    "w3.json": ("newX25519Key EcdsaP256Signer Ed25519KeyPair RSAPublicKey",
                                {"X25519", "ECDSA", "P-256", "Ed25519", "RSA"}),
                    "w4.json": ("signedDSA ECDHEphemeral", {"DSA", "ECDH"}),
                    "w5.json": ("ecdhE", {"ECDHE"}),
                    "w6.json": ("üRSA DSAKü", {"RSA", "DSA"}), "w7.json": ("XmlDsa", {"DSA"}), "w8.json": ("xml_dsa", {"DSA"})})

    def test_whole_words_do_not_count(self):
        self.finds({"n.json": ("traversal MP256 P2560 isDSAllowed 0x448 universal RSAPSSX dürsa RSAé", [])})

    def test_other_words_for_the_same_kinds(self):
        words = {"RSA": "RSA2048 rsa4096_key SHA256WithRSAPSS RSASSA-PKCS1-v1_5 RSAES_OAEP_SHA_256 genrsa",
                 "secp256k1": "ES256K es256k", "P-256": "nistp256 NISTP256_SHA256", "P-384": "nistp384", "P-521": "ssh-nistp521",
                 "X25519": "Noise_XX_25519_ChaChaPoly_SHA256 Noise_XXfallback+psk0_25519_AESGCM_SHA256",
                 "X448": "noise_ik_448_aesgcm_sha512"}
        self.finds({f"{name}-{number}.json": (word, {name}) for name, text in words.items() for number, word in enumerate(text.split())})

    def test_other_words_that_do_not_count(self):
        # A number alone is no key. In a name of Noise a + stands between an old and a new kind.
        self.finds({"a.json": ("wg_25519 25519 sha3_448 genrsakey RSA2048x es256kx nistp2560 mynoise_xx_25519", []),
                    "b.json": ("Noise_XXhfs_25519+Kyber1024_ChaChaPoly_BLAKE2s", {BESIDE})})

    def test_new_kinds_do_not_count(self):
        words = "ML-DSA-65 ml_dsa MlDsa65 mldsa44 SLH-DSA slhdsa FN-DSA FNDSA MLKEM768 ml-kem Kyber768 dilithium2 sntrup761 SPHINCS"
        self.finds({"n.json": (words, [])})

    def test_the_old_half_of_a_pair(self):
        """The new kind is taken out with its number, and what is left counts. A pair is good only when somebody has said so."""
        words = """X25519MLKEM768 mlkem768x25519-sha256 sntrup761x25519-sha512@openssh.com X25519Kyber768Draft00 x25519-ml-kem x25519_ML_KEM
            X25519-MLDSA65 x25519_ml_dsa_65 X25519SLHDSA x25519-fn-dsa dilithium2x25519 SPHINCS-X25519"""
        self.finds({f"{number}.json": (word, {BESIDE}) for number, word in enumerate(words.split())}
                   | {"a.json": ("SecP256r1MLKEM768", {"secp256r1 beside a new kind"}),
                      "b.json": ("rsa-mldsa44", {"RSA beside a new kind"}),
                      "c.json": ("X25519MLKEM768:X25519", {BESIDE, "X25519"}), "d.json": ("X25519, MLKEM768", {"X25519"}),
                      "e.json": ("X25519+MLKEM768", {"X25519"})})


class Files(Repository):
    def test_which_files(self):
        ignored = """docs/B.TXT a.md a.markdown a.rst a.adoc notice-more LICENSE Licence-MIT COPYING
            x/package-lock.json a.lock a.lockb a.lockfile go.sum a.lock.json a-lock.yaml npm-shrinkwrap.json Package.resolved
            Cargo.toml package.json pyproject.toml go.mod Package.swift MODULE.bazel
            src/tests.rs test.c test_a.py a_test.go a_tests.c a.test.ts a.spec.js KeyTest.java KeyTests.swift
            test/a.c a/Tests/b.swift __tests__/a.js testdata/a.c fixtures/a.c E2E/a/b.ts"""
        looked = """src/latest.rs contest/a.py attest.py docs/conf.py Caddyfile a.unknown cargo.toml mypackage.json TEST_a.py
            src/license.rs notices.py licences.unknown COPYING.x b.md/a.c"""
        self.finds(dict.fromkeys(ignored.split(), ("RSA", [])) | dict.fromkeys(looked.split(), ("RSA", {"RSA"})))

    def test_only_committed_files_count(self):
        self.commit({"ok.rs": "nothing"})
        (self.repo / "ok.rs").write_text("RSA uncommitted")
        (self.repo / "new.rs").write_text("DSA uncommitted")
        (self.repo / "staged.rs").write_text("ECDSA uncommitted")
        self.git("add", "staged.rs")
        code, red, lines = self.start()
        self.assertEqual((code, red), (0, []))
        self.assertEqual(lines[-1], "Looked at 1 files. 0 of them name such a kind of key")

    def test_it_says_what_it_has_not_looked_at(self):
        self.commit({"a.rs": "x", "b.sh": "RSA", "a.md": "RSA", "b.md": "RSA", "go.sum": "RSA", "tests/a.rs": "RSA\0"})
        (self.repo / "b.sh").chmod(0o755)
        self.git("commit", "-q", "-a", "-m", "a file that can be started")
        code, red, lines = self.start()
        self.assertEqual((code, red), (1, [f"b.sh:1 {UNKNOWN.format('RSA')}"]))
        self.assertEqual(lines, ["Not looked at: 2 documents, 1 lists of libraries, 1 tests",
                                 "Looked at 2 files. 1 of them name such a kind of key"])

    def test_nothing_to_look_at_is_red(self):
        for files, left in ({}, []), ({"a.md": "RSA"}, ["Not looked at: 1 documents"]):
            with self.subTest(files=files):
                self.commit(files)
                last = "Looked at 0 files. 0 of them name such a kind of key"
                self.assertEqual(self.start(), (1, ["No file was looked at. So nobody knows which kinds of keys there are"], [*left, last]))

    def test_a_content_that_is_no_utf_8(self):
        self.commit({"a.c": b"\xff RSA"})
        self.assertEqual(self.start()[1], [f"a.c:1 {UNKNOWN.format('RSA')}"])

    def test_paths_that_are_not_plain(self):
        self.commit({"a\n\x1b[31m::b##[c.rs": "RSA", os.fsdecode(b"c\xfe.rs"): "RSA", os.fsdecode(b"c\xff.rs"): "DSA"})
        wanted = (r"a\n\x1b[31m: :b## [c.rs:1", "RSA"), (r"c\xfe.rs:1", "RSA"), (r"c\xff.rs:1", "DSA")
        self.assertEqual(self.start()[1], [f"{place} {UNKNOWN.format(name)}" for place, name in wanted])


class Comments(Repository):
    def test_hash_comments(self):
        text = "# ES256\na = RSA  # ES384\ns = ' # DSA'\nt = \" # ECDSA\" # ES512\nu=1#P-256\n"
        counts = {"RSA", "DSA", "ECDSA", "P-256"}
        files = """a.py a.sh a.bash a.toml a.yml a.yaml a.cfg a.conf a.ini a.service a.socket a.timer a.rb a.tf a.bzl a.bazel a.mk a.nix
            Dockerfile Containerfile Makefile b/Caddyfile Justfile"""
        self.finds(dict.fromkeys(files.split(), (text, counts))
                   | dict.fromkeys(("c.json", "MyDockerfile"), (text, counts | {"ES256", "ES384", "ES512"})))

    def test_slash_comments(self):
        text = "\n".join(["int a = DSA; // RSA", "/// ECDSA", "b;//ES256", 'u = "https://x/ES384"; // ES512', 's = "x // RS256"; // PS384',
                          "/* a", "RS384", "*/ int c = ECDH; /* RS512 */", "x/*Ed448*/",
                          "{/*X448*/ }/*X448*/ (/*X448*/ )/*X448*/ ,/*X448*/", "/* PS256"])
        counts = {"DSA", "ES384", "RS256", "ECDH", "Ed448", "PS256"}
        files = """a.rs a.swift a.js a.mjs a.cjs a.jsx a.ts a.mts a.cts a.tsx a.c a.cc a.cpp a.cs a.h a.hh a.hpp a.go a.java a.kt
            a.proto a.css a.m"""
        self.finds(dict.fromkeys(files.split(), (text, counts)) | {"a.json": ("// RSA /* DSA */", {"RSA", "DSA"})})

    def test_html_comments(self):
        text = "\n".join(["<!--", "ES256", "--> ECDH X<!-- DSA -->RSA", "<!-- ECDSA"])
        self.finds(dict.fromkeys(("a.html", "a.htm", "a.xml", "a.svg", "a.plist", "a.vue"), (text, {"ECDH", "RSA", "ECDSA"})))

    def test_python_texts(self):
        good = '"""ES256\n  # and it ends here"""\n\ndef f():\n    """ES384"""\n    return "RSA"\n'
        places = 'x = "üüüüüüüü"; "ES512"; y = DSA\n\x0c\n"""\nES256"""; z = ECDH\nclass A:\n    "PS256"\n'
        self.finds({"good.py": (good, {"RSA"}), "places.py": (places, {"DSA", "ECDH"}), "bad.py": ('"""ECDSA"""\ndef f(:\n', {"ECDSA"}),
                    # ast can give up on these two: the one is very long, and the other one very deep.
                    "long.py": ("x = " + "+".join(["RSA"] * 20000), {"RSA"}), "deep.py": ("x = " + "-" * 20000 + "RSA", {"RSA"})})

    def test_rust_test_modules(self):
        text = "\n".join(["#[cfg(test)]", "mod tests {", "    fn a() { let _ = ES256; }", "} // the end", "const B: X = RSA;",
                          "fn b() {", "}", "#[cfg(test)]", "#[allow(dead_code)]",
                          "pub mod tests {", "    let _ = ES384;", "}", "let _ = DSA;", "",
                          "#[cfg(test)]", "use p256::ecdsa;", "fn c() {", "    let _ = ECDH;", "}"])
        want = {"RSA", "DSA", "P-256", "ECDSA", "ECDH"}
        self.finds({"t.rs": (text, want), "windows.rs": (text.replace("\n", "\r\n"), want)})

    def test_the_line_behind_a_comment(self):
        self.commit({"a.rs": "/* a\nb */ x\n\nRSA\nRSA", "b.py": '"""a\nb"""\nk = RSA', "mac.sh": "# a\rRSA"})
        self.assertEqual([line.split(" ")[0] for line in self.start()[1]], ["a.rs:4", "b.py:3", "mac.sh:2"])
