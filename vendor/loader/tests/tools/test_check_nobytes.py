#!/usr/bin/env python3
"""tests/tools/test_check_nobytes.py

Purpose: the negative controls of tools/check-nobytes.py (CML-002 items 6 and 9).
         Each case builds a throwaway git repository, plants one file, and requires
         the gate to exit 1 naming the expected kind (a crash or usage error, exit 2,
         cannot pass for a rejection). The positive controls require exit 0. Every
         fixture is generated here at run time from a fixed generator; no game byte,
         no work/ file and nothing outside the throwaway directory is read. It also
         holds the bypass regressions of an earlier review (the 25-case probe and
         the staged-blob, missing-file, git-config and unreadable-file cases) and the
         golden corpus, whose verdicts are pinned by a hash that civ4-engine-fixes
         pins to the same value.
Authors: Matt Modene (@mattmodene)

Run: python3 -I -B tests/tools/test_check_nobytes.py   (from the repository root)
"""

import base64
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "..", "tools", "check-nobytes.py")
REPO = os.path.join(HERE, "..", "..")

spec = importlib.util.spec_from_file_location("check_nobytes", TOOL)
cn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn)

# The rule-set id both repositories must report (CML-002, the same rules in both).
# Change it only together with civ4-engine-fixes' tools/check-nobytes.py.
EXPECTED_RULES_HASH = "6406cf007b97"
# The hash of the tool body itself (everything from the first import on). It is the same in both
# repositories: `make nobytes-rules-hash` prints it beside the rule-set id, and an edit to one copy
# fails this test until the pin and the other copy move with it.
EXPECTED_BODY_HASH = "ef2bfa89940f"
# The verdicts of the golden corpus below (the same corpus text is in both repositories' tests,
# so logic that drifts outside RULES in one tool fails that repository's test).
EXPECTED_CORPUS_HASH = "6f599c88d4d0"

FAILURES = 0


def check(cond, what):
    global FAILURES
    print(("ok    " if cond else "FAIL  ") + what)
    if not cond:
        FAILURES += 1


def lcg(seed, n):
    x = seed
    out = bytearray()
    for _ in range(n):
        x = (x * 1664525 + 1013904223) & 0xFFFFFFFF
        out.append(x >> 24)
    return bytes(out)


# Git runs without the user's configuration, templates and excludes (the gate does the same).
GITENV = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)


def git(root, *args, check=True):
    return subprocess.run(["git", "-C", root, "-c", "core.excludesFile=" + os.devnull] + list(args),
                          env=GITENV, check=check, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


GITIGNORE = "\n".join(
    ["*.rawsig", "*.sig", "!*.sighash", "signatures.local/", ".local/", "*.local", "work/",
     "*.pdb", "*.pdbmap", "*.symmap", "*.map", "*.map.tmp-[0-9]*-[0-9]*", "*.dmp", "*.mdmp", "*.bin"]) + "\n"


class Repo:
    """A throwaway git repository holding a valid .gitignore and one clean file."""

    def __init__(self, gitignore=GITIGNORE):
        self.tmp = tempfile.TemporaryDirectory(prefix="nobytes-")
        self.root = self.tmp.name
        subprocess.run(["git", "init", "-q", "--template=", self.root], check=True, env=GITENV)
        self.put(".gitignore", gitignore.encode())
        self.put("README.md", b"# fixture\n\nplain prose\n")

    def put(self, rel, data, add=True, force=False):
        full = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(data)
        if add:
            git(self.root, "add", *(["-f"] if force else []), "--", rel)

    def commit(self):
        git(self.root, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "-q", "-m", "x")

    def gate(self, env=None):
        proc = subprocess.run([sys.executable, "-I", TOOL, "--root", self.root],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        return proc.returncode, proc.stdout.decode() + proc.stderr.decode()

    def close(self):
        self.tmp.cleanup()


def rejects(what, kind, setup, gitignore=GITIGNORE):
    repo = Repo(gitignore)
    try:
        setup(repo)
        rc, out = repo.gate()
        check(rc == 1 and (": " + kind + ":") in out, "rejects %s (exit %d, kind %s)" % (what, rc, kind))
        return out
    finally:
        repo.close()


def accepts(what, setup, gitignore=GITIGNORE):
    repo = Repo(gitignore)
    try:
        setup(repo)
        rc, out = repo.gate()
        check(rc == 0, "accepts %s (exit %d)" % (what, rc))
        if rc != 0:
            print(out)
    finally:
        repo.close()


ALLOW = "tools/nobytes-digests.txt"


def digest_key(hex_text):
    """The allow-list key: SHA-256 of the lower-case hex digits (specified here, independent of the tool)."""
    return hashlib.sha256(hex_text.lower().encode("ascii")).hexdigest()


def allow_line(path, hex_text, source):
    """One allow-list line: the path, the content key, the comment (the entry is for that path only)."""
    return path + "  " + digest_key(hex_text) + "  # " + source + "\n"


PROV = "sha256sum of a published vector"      # a comment with provenance wording
ARR = "synthetic fixture of our own"


def spaced(data, sep=" "):
    return sep.join("%02X" % b for b in data)


GS_DIR = "docs/graphs/g/"
GS_FILE = GS_DIR + "graph.state.json"


def graph_state(pins, **top):
    """The text of a graph state file (indent 2, sorted keys, as the graph manager writes it)."""
    doc = {"graph": "4b7e1b15-ad92-4247-b729-34191c506482", "pins": pins, "schemaVersion": 1}
    doc.update(top)
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def graph_pin(sha, unit="docs/architecture/adrs/x/X-001-a.md", **extra):
    pin = {"pinnedAt": "2026-12-01T21:50:42Z", "record": "1eac6f92-53da-5646-812e-78dd279e91a9", "sha256": sha, "unit": unit}
    pin.update(extra)
    return pin


def graph_state_cases(d64):
    """Corpus rows for the graph state file (owner decision 2026-12-01): a valid one passes, anything else is judged."""
    bp, gs = "byte-pattern", "graph-state"
    other = lcg(31, 32).hex()
    good = graph_state([graph_pin(d64), graph_pin(other, unit="docs/a.md")])
    return [
        ("graph state, valid", GS_FILE, good, []),
        ("graph state, no pins", GS_FILE, graph_state([]), []),
        ("graph state, valid, without schemaVersion", GS_FILE, good.replace('  "schemaVersion": 1,\n', "").replace(',\n  "schemaVersion": 1', ""), []),
        ("graph state, the same content at another path", "docs/graph.state.json", good, [bp]),
        ("graph state, the same content one directory too deep", "docs/graphs/g/h/graph.state.json", good, [bp]),
        ("graph state, the same content under another name", GS_DIR + "graph.json", good, [bp]),
        ("graph state, an extra hex-carrying pin key", GS_FILE, graph_state([graph_pin(d64, note=other)]), [bp]),
        ("graph state, an extra hex-carrying top-level key", GS_FILE, graph_state([graph_pin(d64)], notes=other), [bp]),
        ("graph state, hex in the record", GS_FILE, graph_state([dict(graph_pin(d64), record=other)]), [bp]),
        ("graph state, a digest of another length", GS_FILE, graph_state([graph_pin(other[:40])]), [bp]),
        ("graph state, an upper-case digest", GS_FILE, graph_state([graph_pin(d64.upper())]), [bp]),
        ("graph state, a digest with a prefix", GS_FILE, graph_state([graph_pin("0x" + d64)]), [bp]),
        ("graph state, an absolute unit", GS_FILE, graph_state([graph_pin(d64, unit="/docs/a.md")]), [bp]),
        ("graph state, a unit with ..", GS_FILE, graph_state([graph_pin(d64, unit="docs/../../a.md")]), [bp]),
        ("graph state, a unit with a drive letter", GS_FILE, graph_state([graph_pin(d64, unit="C:/a.md")]), [bp]),
        ("graph state, a pin with no unit", GS_FILE, graph_state([{"sha256": d64}]), [bp]),
        ("graph state, a digest that is not a string", GS_FILE, graph_state([graph_pin(12)]), []),
        ("graph state, a pin that is not an object", GS_FILE, graph_state([d64]), [bp]),
        ("graph state, pins that are not an array", GS_FILE, graph_state({"x": d64}), [bp]),
        ("graph state, a second sha256 text inside a string", GS_FILE,
         graph_state([graph_pin(d64, unit='a.md"sha256": "%s"' % other)]), [bp]),
        ("graph state, malformed JSON (truncated)", GS_FILE, good[:-12], [bp, gs]),
        ("graph state, malformed JSON (trailing comma), no hex", GS_FILE, '{"graph": "g", "pins": [],}\n', [gs]),
        ("graph state, empty", GS_FILE, "", [gs]),
        ("graph state, a duplicate key", GS_FILE, good.replace('"graph":', '"graph": "x", "graph":', 1), [bp, gs]),
        ("graph state, not valid UTF-8", GS_FILE, b"\xff\xfe{}", ["binary-blob"]),
    ]


def golden_corpus():
    """The golden corpus: (name, path, bytes, expected finding kinds). Generated, no real bytes.

    The same function sits in civ4-mod-loader's and civ4-engine-fixes' tests; both pin the same
    EXPECTED_CORPUS_HASH, so a verdict that changes in one tool, outside or inside RULES, fails.
    """
    raw = bytes((i * 37 + 11) & 255 for i in range(64))
    hx = raw.hex()
    d64, d32, d40 = lcg(21, 32).hex(), lcg(22, 16).hex(), lcg(23, 20).hex()
    b64 = base64.b64encode(raw * 8).decode()
    bp, enc = "byte-pattern", "encoded-blob"
    dwv = [int.from_bytes(raw[i:i + 4], "little") for i in range(0, 32, 4)]
    dw = lambda n: ", ".join("0x%08X" % v for v in dwv[:n])
    wrapped = "\n".join(b64[i:i + 76] for i in range(0, 700, 76)) + "\n"
    tok = lambda n: ", ".join("0x%02X" % b for b in raw[:n])
    c = [
        ("md 64 hex, word 'should'", "a.md", "This should be %s\n" % hx, [bp]),
        ("md 64 hex alone", "a.md", hx + "\n", [bp]),
        ("md 32 hex, word hash", "a.md", "hash %s\n" % hx[:32], [bp]),
        ("md 64 hex, word shared", "a.md", "shared: %s\n" % hx, [bp]),
        ("cpp 64 hex, hash far above", "a.cpp", "// hash\n" + "\n" * 30 + 'const char* p = "%s";\n' % hx, [bp]),
        ("txt 62 hex", "a.txt", hx[:62] + "\n", [bp]),
        ("txt 30 hex", "a.txt", hx[:30] + "\n", [bp]),
        ("txt 16 hex", "a.txt", hx[:16] + "\n", [bp]),
        ("txt 15 hex", "a.txt", hx[:15] + "\n", []),
        ("txt xxd groups", "a.txt", " ".join(hx[i:i + 4] for i in range(0, 64, 4)) + "\n", [bp]),
        ("txt xxd offsets", "a.txt", "".join("%08x: %s\n" % (o, " ".join(hx[i:i + 4] for i in range(o * 2, o * 2 + 32, 4)))
                                            for o in (0, 16)), [bp]),
        ("txt base64 wrapped", "a.txt", wrapped, [enc]),
        ("txt base64 100", "a.txt", b64[:100] + "\n", [enc]),
        ("txt base64 40", "a.txt", b64[:40] + "\n", []),
        ("txt decimal list", "a.txt", ", ".join(str(b) for b in raw) + "\n", [bp]),
        ("txt counting table", "a.txt", ", ".join(str(i) for i in range(1, 30)) + "\n", []),
        ("txt decimal over 255", "a.txt", ", ".join(str(b * 3) for b in raw[:20]) + "\n", []),
        ("cpp 31 tokens", "a.cpp", "{" + tok(31) + "}\n", [bp]),
        ("cpp 16 tokens", "a.cpp", "{" + tok(16) + "}\n", [bp]),
        ("cpp 15 tokens", "a.cpp", "{" + tok(15) + "}\n", []),
        ("cpp tokens one per line", "a.cpp", "{\n" + "".join("  0x%02X,\n" % b for b in raw[:40]) + "}\n", [bp]),
        ("cpp tokens with comments", "a.cpp", "".join("0x%02X, 0x%02X, // x\n" % (raw[i], raw[i + 1]) for i in range(0, 40, 2)), [bp]),
        ("cpp 4 dword constants", "a.cpp", "{" + dw(4) + "}\n", [bp]),
        ("cpp 3 dword constants", "a.cpp", "{" + dw(3) + "}\n", []),
        ("cpp 8 packed 6-digit constants", "a.cpp", "{0x3C8C3C, 0xC8B464, 0xE6D28C, 0x78A050, 0xF0F0F0, 0x8C6E50, 0x646464, 0xA05050}\n", []),
        ("md 4 assembler dwords", "a.md", "dd " + ", ".join(("%08Xh" % v) if v < 0xA0000000 else ("0%08Xh" % v) for v in dwv[:4]) + "\n", [bp]),
        ("py fromhex 31 spaced", "a.py", "p='" + " ".join("%02X" % b for b in raw[:31]) + "'\n", [bp]),
        ("md 5 plain numbers", "a.md", "85 17 33 12 90\n", []),
        ("md 4-space separators", "a.md", "    ".join("%02X" % b for b in raw[:5]) + "\n", [bp]),
        ("md 3 tokens x 3 lines", "a.md", "".join(spaced(raw[i:i + 3]) + "\n" for i in (0, 3, 6)), [bp]),
        ("md 3 tokens x 2 lines", "a.md", "".join(spaced(raw[i:i + 3]) + "\n" for i in (0, 3)), []),
        ("md assembler h tokens", "a.md", "db " + ", ".join("0%02Xh" % b for b in raw[:5]) + "\n", [bp]),
        ("md 0x no separator", "a.md", "".join("0x%02X" % b for b in raw[:4]) + "\n", [bp]),
        ("md backslash x", "a.md", "".join("\\x%02X" % b for b in raw[:5]) + "\n", [bp]),
        ("md dashed tokens", "a.md", "-".join("%02X" % b for b in raw[:5]) + "\n", [bp]),
        ("md 9 lone 0x lines", "a.md", "".join("0x%02X,\n" % b for b in raw[:9]), [bp]),
        ("md 7 lone 0x lines", "a.md", "".join("0x%02X,\n" % b for b in raw[:7]), []),
        ("md utf-16", "a.md", "8B 45 08 33 C0\n".encode("utf-16"), ["binary-blob"]),
        ("md prose with hex words", "a.md", "be as bad as a decade ago, fed and dead\n", []),
        ("md mask", "a.md", "mask " + "FF" * 40 + "\n", []),
        ("md hex alphabet", "a.md", "digits 0123456789abcdef and 0123456789ABCDEF\n", []),
        ("md labelled digest not listed", "a.md", "SHA-256 %s\n" % d64, [bp]),
        ("md labelled digest [L]", "a.md", "SHA-256 %s\n" % d64, []),
        ("md md5 label on 64 digits [L]", "a.md", "md5 %s\n" % d64, [bp]),
        ("md digest, no label [L]", "a.md", "digest %s\n" % d64, [bp]),
        ("md sha1 label on 40 digits, not listed", "a.md", "sha-1: %s\n" % d40, [bp]),
        ("cpp labelled digest [L]", "a.cpp", "// SHA-256\nconst char* k = \"%s\";\n" % d64, []),
        ("cpp 20-token array [L]", "tests/a.cpp", "{" + tok(20) + "}\n", []),
        ("md 20-token array [L] (exempt in source files only)", "a.md", tok(20) + "\n", [bp]),
        ("cpp 20-token array in a production path [L]", "src/a.cpp", "{" + tok(20) + "}\n", [bp]),
        ("cpp 20-token array, listed for another path [L]", "tests/b.cpp", "{" + tok(20) + "}\n", [bp]),
        ("cpp 20-token array in a named path [L]", "hook/lde.h", "{" + tok(20) + "}\n", []),
        ("md labelled digest, listed for another path [L]", "b.md", "SHA-256 %s\n" % d64, [bp]),
        ("md labelled digest, comment without provenance [LP]", "a.md", "SHA-256 %s\n" % d64, [bp]),
        ("cpp 28-digit hex string [L]", "tests/a.cpp", "const char* k = \"%s\";\n" % hx[:28], []),
        ("cpp 28-digit hex string in a production path [L]", "src/a.cpp", "const char* k = \"%s\";\n" % hx[:28], [bp]),
        ("cpp decimal list is never exempt [L]", "tests/a.cpp", "int k[] = {" + ", ".join(str(b) for b in raw[:20]) + "};\n", [bp]),
        ("sighash grammar line", "signatures/img/a.sighash",
         "window rva=0x00001000 length=32 mask=" + "FF" * 32 + " sha256=" + d64 + " ; a site\n", []),
        ("sighash line, hex groups in the description", "signatures/img/a.sighash",
         "window rva=0x00001000 length=32 mask=" + "FF" * 32 + " sha256=" + d64 + " ; " + " ".join(hx[i:i + 4] for i in range(0, 24, 4)) + "\n", [bp]),
        ("sighash label with no grammar", "signatures/img/a.sighash", "sha256 %s\n" % d64, [bp]),
        ("allow-list file", "tools/nobytes-digests.txt", "a.md  " + digest_key("00ff") + "  # a source\n", []),
        ("allow-list file, old key-only line", "tools/nobytes-digests.txt", digest_key("00ff") + "  # a source\n", ["allow-list", bp]),
        ("allow-list file, bad line", "tools/nobytes-digests.txt", "zz  # a source\n", ["allow-list"]),
        ("allow-list file, duplicate entry", "tools/nobytes-digests.txt",
         ("a.md  " + digest_key("00ff") + "  # a source\n") * 2, ["allow-list"]),
        ("allow-list file, bytes in a comment", "tools/nobytes-digests.txt",
         "a.md  " + digest_key("00ff") + "  # src: " + spaced(raw[:6]) + "\n", [bp]),
        ("allow-list file, bytes in a header comment", "tools/nobytes-digests.txt", "# " + spaced(raw[:8]) + "\n", [bp]),
        ("allow-list file, a 64-digit key in a comment", "tools/nobytes-digests.txt",
         "a.md  " + digest_key("00ff") + "  # also " + hx + "\n", [bp]),
        ("cpp 4 dwords, u suffix", "a.cpp", "{" + ", ".join("0x%08Xu" % v for v in dwv[:4]) + "}\n", [bp]),
        ("cpp 4 dwords, UL suffix", "a.cpp", "{" + ", ".join("0x%08XUL" % v for v in dwv[:4]) + "}\n", [bp]),
        ("cpp 4 dwords, mixed ull and L suffixes", "a.cpp", "{0x%08Xull, 0x%08XL, 0x%08XLU, 0x%08XU}\n" % tuple(dwv[:4]), [bp]),
        ("cpp 3 dwords, u suffix", "a.cpp", "{" + ", ".join("0x%08Xu" % v for v in dwv[:3]) + "}\n", []),
        ("cpp 4 dwords, letters after the suffix are not a suffix", "a.cpp", "{" + ", ".join("0x%08Xuz" % v for v in dwv[:4]) + "}\n", []),
        ("cpp 4 dwords, a line comment on each line", "a.cpp", "".join("0x%08X, // k%d\n" % (v, n) for n, v in enumerate(dwv[:4])), [bp]),
        ("cpp 4 dwords, a block comment between", "a.cpp", "{0x%08X, /* a */ 0x%08X, /* b */ 0x%08X, /* c */ 0x%08X}\n" % tuple(dwv[:4]), [bp]),
        ("cpp 4 dwords, comments naming a fifth dword do not extend the run", "a.cpp", "{0x%08X, 0x%08X, 0x%08X} // 0x%08X\n" % tuple(dwv[:4]), []),
        ("py 4 dwords, a hash comment on each line", "a.py", "".join("0x%08X,  # k%d\n" % (v, n) for n, v in enumerate(dwv[:4])), [bp]),
        ("cpp 3 dwords and a comment, then code", "a.cpp", "{0x%08X, // a\n 0x%08X, // b\n 0x%08X} // c\nint x;\n" % tuple(dwv[:3]), []),
        ("md xxd -g4, 3 lines", "a.md", "".join("%08x: %s  ........\n" % (o, " ".join(raw[o + 4 * k:o + 4 * k + 4].hex() for k in range(4))) for o in (0, 16, 32)), [bp]),
        ("md xxd -g4, 1 line", "a.md", "%08x: %s  ........\n" % (0, " ".join(raw[4 * k:4 * k + 4].hex() for k in range(4))), [bp]),
        ("md objdump -s, 2 lines", "a.md", "".join(" %04x %s  ........\n" % (0x1000 + o, " ".join(raw[o + 4 * k:o + 4 * k + 4].hex() for k in range(4))) for o in (0, 16)), [bp]),
        ("md xxd -g4 -c4, 3 lines", "a.md", "".join("%08x: %s  ....\n" % (o, raw[o:o + 4].hex()) for o in (0, 4, 8)), [bp]),
        ("md xxd -g4 -c4, 2 lines", "a.md", "".join("%08x: %s  ....\n" % (o, raw[o:o + 4].hex()) for o in (0, 4)), []),
        ("md 4 bare words in prose", "a.md", "the words " + " ".join(raw[4 * k:4 * k + 4].hex() for k in range(4)) + " follow\n", [bp]),
        ("md 3 bare words in prose", "a.md", "the words " + " ".join(raw[4 * k:4 * k + 4].hex() for k in range(3)) + " follow\n", []),
        ("md 4 bare 8-digit decimal words", "a.md", "ids 20261201 20261202 20261203 20261204\n", []),
        ("md a column of single bare words", "a.md", "".join(raw[4 * k:4 * k + 4].hex() + "\n" for k in range(6)), []),
        ("md 3 lines of one bare word and a name", "a.md", "".join("image-%s notes\n" % raw[4 * k:4 * k + 4].hex() for k in range(3)), []),
        ("md 4 bare words, wide gaps do not chain", "a.md", "          ".join(raw[4 * k:4 * k + 4].hex() for k in range(4)) + "\n", []),
        ("md 4 words of 7 and 9 digits", "a.md", "0b30c1 0b30c1d2e 0b30c1 0b30c1d2e 0b30c1\n", []),
        ("nul blob", "a.txt", raw + b"\0" + raw, ["binary-blob"]),
        ("zip magic", "a.txt", b"PK\x03\x04 x", ["binary-blob"]),
        ("not utf-8", "a.txt", b"caf\xe9 \xff\xfe", ["binary-blob"]),
        # Review fix-ups (2026-12-01): the MSVC suffix, the C++14 digit separator, #define lines.
        ("cpp 4 dwords, i64 suffix", "a.cpp", "{" + ", ".join("0x%08Xi64" % v for v in dwv[:4]) + "}\n", [bp]),
        ("cpp 4 dwords, ui64 suffix", "a.cpp", "{" + ", ".join("0x%08XUI64" % v for v in dwv[:4]) + "}\n", [bp]),
        ("cpp 3 dwords, i64 suffix", "a.cpp", "{" + ", ".join("0x%08Xi64" % v for v in dwv[:3]) + "}\n", []),
        ("cpp 4 dwords, a digit separator inside each", "a.cpp",
         "{" + ", ".join("0x%04X'%04X" % (v >> 16, v & 0xFFFF) for v in dwv[:4]) + "}\n", [bp]),
        ("cpp 4 dwords joined by a quote", "a.cpp", "{" + "'".join("0x%08X" % v for v in dwv[:4]) + "}\n", [bp]),
        ("md 4 dwords joined by a quote", "a.md", "'".join("0x%08X" % v for v in dwv[:4]) + "\n", [bp]),
        ("cpp 4 #define lines of dwords", "a.cpp", "".join("#define K%d 0x%08Xu\n" % (n, v) for n, v in enumerate(dwv[:4])), [bp]),
        ("cpp 4 #define lines of dwords, spaced and with a macro argument", "a.cpp",
         "".join("#  define  K%d(x)  0x%08XUL // c\n" % (n, v) for n, v in enumerate(dwv[:4])), [bp]),
        ("cpp 3 #define lines of dwords", "a.cpp", "".join("#define K%d 0x%08Xu\n" % (n, v) for n, v in enumerate(dwv[:3])), []),
        ("cpp 4 #define lines, a statement between", "a.cpp",
         "#define K0 0x%08Xu\n#define K1 0x%08Xu\nint x;\n#define K2 0x%08Xu\n#define K3 0x%08Xu\n" % tuple(dwv[:4]), []),
        ("py 4 dwords after a hash comment line", "a.py", "# k\n" + "".join("K%d = 0x%08X\n" % (n, v) for n, v in enumerate(dwv[:4])), []),
    ] + graph_state_cases(d64)
    return [(n, p, d.encode() if isinstance(d, str) else d, k) for n, p, d, k in c]


def golden():
    raw = bytes((i * 37 + 11) & 255 for i in range(64))
    d64, k20, k28 = digest_key(lcg(21, 32).hex()), digest_key(raw[:20].hex()), digest_key(raw.hex()[:28])
    listed = {("a.md", d64): PROV, ("a.cpp", d64): PROV,
              ("tests/a.cpp", k20): ARR, ("a.md", k20): ARR, ("src/a.cpp", k20): ARR, ("hook/lde.h", k20): ARR,
              ("tests/a.cpp", k28): ARR, ("src/a.cpp", k28): ARR,
              ("tests/a.cpp", digest_key("".join("%02x" % b for b in raw[:20]))): ARR}
    lists = {"[L]": listed, "[LP]": {("a.md", d64): "a hash of something"}}
    # The "listed" cases are judged with the allow-list; the "not listed" ones without it.
    rows, ok = [], True
    for name, path, data, want in golden_corpus():
        use = next((v for k, v in lists.items() if k in name), {})
        got = sorted(set(k for _l, k, _d in cn.check_content(path, data, use)))
        if got != sorted(want):
            ok = False
            print("FAIL  golden %-50s want %s got %s" % (name, sorted(want), got))
        rows.append([path, hashlib.sha256(data).hexdigest(), got])
    check(ok, "the golden corpus gives its expected verdicts (%d cases)" % len(rows))
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:12]
    check(digest == EXPECTED_CORPUS_HASH, "the golden corpus verdict hash is %s (got %s; civ4-engine-fixes pins the same)"
          % (EXPECTED_CORPUS_HASH, digest))



def main():
    data = lcg(7, 64)
    # A byte run that has a hex letter whatever the generator gives.
    data = bytes([0x8B]) + data[1:]
    raw = bytes((i * 37 + 11) & 255 for i in range(64))
    hx = raw.hex()

    check(cn.rules_hash()[:12] == EXPECTED_RULES_HASH,
          "rule-set id is %s (engine-fixes must report the same)" % EXPECTED_RULES_HASH)
    with open(TOOL, "rb") as fh:
        body = fh.read()
    body_id = hashlib.sha256(body[body.index(b"\nimport argparse\n") + 1:]).hexdigest()[:12]
    check(body_id == cn.body_hash()[:12], "the tool's own body hash agrees with this test's computation")
    check(body_id == EXPECTED_BODY_HASH,
          "the tool body hash is %s (got %s; both repositories' copies must report the same)" % (EXPECTED_BODY_HASH, body_id))

    # --- the committed repository itself: exit 0 ---
    # A repository's own .gitignore is its own file, not a kit file: a tree that holds the kit alone (the closure self-test of
    # CML-005, tests/tools/test_kit_closure.py) has none, and the repository's own `make check-nobytes` is what judges a repository.
    if os.path.isfile(os.path.join(REPO, ".gitignore")):
        proc = subprocess.run([sys.executable, "-I", TOOL, "--root", REPO], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        check(proc.returncode == 0, "the repository as it stands passes (exit %d)" % proc.returncode)
    else:
        check(True, "the repository's own state is not judged here: no .gitignore at its root (a tree that holds the kit alone)")

    # --- negative controls: one per forbidden kind ---
    for kind, suffixes in sorted(cn.RULES["forbidden_suffixes"].items()):
        for suffix in suffixes:
            rejects("a planted %s file (%s)" % (kind, suffix), kind,
                    lambda r, s=suffix: r.put("docs/planted" + s, b"text only\n", force=True))
    # The map tool's temporary (tools/civml-pdbmap.cpp): a run that was killed can leave one, holding some or all of a map.
    leftover = "0" * 32 + "-1.map.tmp-1234-0"
    rejects("a leftover temporary of a map", "map-file",
            lambda r: r.put("docs/" + leftover, b"text only\n", force=True))
    rejects("a leftover temporary of a map in upper case (case-insensitive)", "map-file",
            lambda r: r.put("docs/" + leftover.upper(), b"text only\n", force=True))
    accepts("an untracked leftover temporary of a map, which .gitignore ignores",
            lambda r: r.put("out/" + leftover, b"text only\n", add=False))
    accepts("names that only contain .map",
            lambda r: [r.put("docs/" + n, b"text only\n", force=True) for n in ("a.map.md", "a.map.tmp-notes", "a.map.tmp-1-0.txt")])
    rejects("a .gitignore that lost the map temporary's pattern", "ignore-contract", lambda r: None,
            gitignore=GITIGNORE.replace("*.map.tmp-[0-9]*-[0-9]*\n", ""))
    rejects("a planted file in work/", "local-only", lambda r: r.put("work/notes.txt", b"x\n", force=True))
    rejects("a planted file in signatures.local/", "local-only",
            lambda r: r.put("signatures.local/a.txt", b"x\n", force=True))
    rejects("a planted file in a .local directory", "local-only", lambda r: r.put("sub/.local/a.txt", b"x\n", force=True))
    rejects("an upper-case suffix (case-insensitive)", "raw-signature",
            lambda r: r.put("a.RAWSIG", b"x\n", force=True))

    # --- negative controls: byte-pattern text, in each spelling ---
    rejects("spaced bytes in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", ("The site reads " + spaced(data[:8]) + " here.\n").encode()))
    rejects("colon-separated bytes in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", spaced(data[:8], ":").encode() + b"\n"))
    rejects("a wildcard pattern in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", b"8B ?? ?? 45 FC\n"))
    rejects("a 0x array in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", ", ".join("0x%02X" % b for b in data[:6]).encode() + b"\n"))
    rejects("a backslash-x string in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", "".join("\\x%02x" % b for b in data[:6]).encode() + b"\n"))
    rejects("a contiguous hex string in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", data[:20].hex().encode() + b"\n"))
    rejects("a long array in a source file", "byte-pattern",
            lambda r: r.put("src/a.cpp", ("static const unsigned char k[] = {\n" + ",\n".join(
                "  0x%02X" % b for b in data[:40]) + "};\n").encode()))
    rejects("a long array wrapped over lines in a python file", "byte-pattern",
            lambda r: r.put("tools/a.py", ("K = [\n" + "\n".join("    0x%02X," % b for b in data[:40]) + "\n]\n").encode()))
    rejects("a hex string that names no digest", "byte-pattern",
            lambda r: r.put("docs/a.md", ("note " + data[:32].hex() + "\n").encode()))
    rejects("a pattern placed in a .sighash description", "byte-pattern",
            lambda r: r.put("signatures/img/a.sighash",
                            ("window rva=0x00000000 length=1 mask=FF sha256=" + "0" * 64 + " ; " + spaced(data[:6]) + "\n").encode()))

    # --- negative controls: binary blobs ---
    rejects("a binary blob (NUL bytes) named .txt", "binary-blob", lambda r: r.put("docs/a.txt", data + b"\0\0" + data))
    rejects("a blob with a PE-like start", "binary-blob", lambda r: r.put("docs/a.dat", b"MZ" + b"\0" * 30))
    rejects("a minidump header with no NUL", "binary-blob", lambda r: r.put("docs/a.txt", b"MDMP text only"))
    rejects("a PDB header", "binary-blob", lambda r: r.put("docs/a.txt", b"Microsoft C/C++ MSF 7.00\r\n"))
    rejects("a zip header", "binary-blob", lambda r: r.put("docs/a.txt", b"PK\x03\x04 x"))
    rejects("non-UTF-8 text", "binary-blob", lambda r: r.put("docs/a.txt", b"caf\xe9 \xff\xfe text"))
    rejects("a base64 blob", "encoded-blob",
            lambda r: r.put("docs/a.md", __import__("base64").b64encode(lcg(3, 300)) + b"\n"))
    rejects("an oversize file", "oversize", lambda r: r.put("docs/a.txt", b"a\n" * (cn.T["max_file_bytes"] // 2 + 1)))

    # --- negative controls: hashed signatures and the ignore contract ---
    rejects("a .sighash outside signatures/", "misplaced-sighash",
            lambda r: r.put("docs/a.sighash", b"# nothing\n"))
    rejects("a .gitignore that lost *.rawsig", "ignore-contract", lambda r: None,
            gitignore=GITIGNORE.replace("*.rawsig\n", ""))
    rejects("a .gitignore that lost signatures.local/", "ignore-contract", lambda r: None,
            gitignore=GITIGNORE.replace("signatures.local/\n", "").replace("*.local\n", ""))
    rejects("a .gitignore that ignores .sighash", "ignore-contract", lambda r: None,
            gitignore=GITIGNORE + "*.sighash\n")
    rejects("a raw signature added by force despite the ignore rule", "raw-signature",
            lambda r: r.put("signatures/a.rawsig", b"0x10 " + spaced(data[:4]).encode() + b"\n", force=True))

    # --- positive controls ---
    sighash_line = ("window rva=0x00001000 length=40 mask=" + "FF" * 36 + "00" * 4 + " sha256=" + lcg(9, 32).hex()
                    + " ; a site in our own words\n")
    accepts("a hashed .sighash under signatures/", lambda r: r.put("signatures/img/a.sighash", sighash_line.encode()))
    accepts("a local raw signature that is git-ignored and not added",
            lambda r: (r.put("signatures/img/a.rawsig", b"0x10 " + spaced(data[:8]).encode() + b"\n", add=False),
                       r.put("signatures.local/b.txt", spaced(data[:8]).encode(), add=False),
                       r.put("work/crash.mdmp", data + b"\0", add=False)))
    accepts("a labelled digest that the allow-list lists for that file, and a mask, in a document",
            lambda r: (r.put("docs/a.md", ("SHA-256 of the file: " + lcg(5, 32).hex() + "\nmask " + "FF" * 40 + "\n").encode()),
                       r.put(ALLOW, allow_line("docs/a.md", lcg(5, 32).hex(), "sha256sum of a file, stated in the document").encode())))
    accepts("a list of plain two-digit numbers", lambda r: r.put("docs/a.md", b"The widths are 10 20 30 40 50 60 70.\n"))
    accepts("prose with a few short hex-like words", lambda r: r.put("docs/a.md", b"be as bad as a decade ago, fed and dead\n"))
    accepts("a short synthetic array in a source file (CML-002 items 5 and 10)",
            lambda r: r.put("src/a.cpp", ("static const unsigned char k[] = {" + ", ".join(
                "0x%02X" % b for b in data[:15]) + "};\n").encode()))
    accepts("a labelled digest vector in a source file that the allow-list lists",
            lambda r: (r.put("src/a.cpp", ("// SHA-256 vectors\nconst char* k = \"" + lcg(6, 32).hex() + "\";\n").encode()),
                       r.put(ALLOW, allow_line("src/a.cpp", lcg(6, 32).hex(), "NIST FIPS 180-4 vector").encode())))
    accepts("a long synthetic array under tests/ that the allow-list lists",
            lambda r: (r.put("tests/a.cpp", ("static const unsigned char k[] = {" + ", ".join(
                "0x%02X" % b for b in data[:20]) + "};\n").encode()),
                       r.put(ALLOW, allow_line("tests/a.cpp", bytes(data[:20]).hex(), "our own fixture").encode())))


    # --- Review: the digest exemption needs a label of the right length AND a listed key ---
    d32, d64 = lcg(11, 16).hex(), lcg(12, 32).hex()
    rejects("a labelled 64-digit digest that is not in the allow-list", "byte-pattern",
            lambda r: r.put("docs/a.md", ("SHA-256 " + d64 + "\n").encode()))
    rejects("a listed 64-digit digest with no label", "byte-pattern",
            lambda r: (r.put("docs/a.md", (d64 + "\n").encode()), r.put(ALLOW, allow_line("docs/a.md", d64, PROV).encode())))
    rejects("a listed 64-digit digest whose label is for another length (md5)", "byte-pattern",
            lambda r: (r.put("docs/a.md", ("md5 " + d64 + "\n").encode()), r.put(ALLOW, allow_line("docs/a.md", d64, PROV).encode())))
    rejects("a listed 32-digit digest labelled only by the word 'shared'", "byte-pattern",
            lambda r: (r.put("docs/a.md", ("shared: " + d32 + "\n").encode()), r.put(ALLOW, allow_line("docs/a.md", d32, PROV).encode())))
    rejects("a 64-digit run in a source file whose comment says 'hash' far above it", "byte-pattern",
            lambda r: r.put("src/a.cpp", ("// hash\n" + "\n" * 30 + "const char* p = \"" + d64 + "\";\n").encode()))
    rejects("a 20-digit contiguous hex string (the floor is 16)", "byte-pattern",
            lambda r: r.put("docs/a.md", (data[:10].hex() + "\n").encode()))
    rejects("a malformed allow-list line", "allow-list", lambda r: r.put(ALLOW, b"not a key  # x\n"))
    rejects("an allow-list line with no comment naming its source", "allow-list",
            lambda r: r.put(ALLOW, (hashlib.sha256(b"x").hexdigest() + "\n").encode()))
    rejects("a sha256 value outside the .sighash line grammar", "byte-pattern",
            lambda r: r.put("signatures/img/a.sighash", ("sha256 " + d64 + "\n").encode()))
    rejects("a window line whose description holds hex groups", "byte-pattern",
            lambda r: r.put("signatures/img/a.sighash", (
                "window rva=0x00001000 length=32 mask=" + "FF" * 32 + " sha256=" + d64 + " ; " + " ".join(hx[i:i + 4] for i in range(0, 24, 4)) + "\n").encode()))

    # --- Review: encodings that slipped through (the reviewer's probe, as regressions) ---
    raw = bytes((i * 37 + 11) & 255 for i in range(64))
    hx = raw.hex()
    rejects("xxd-style 4-digit groups", "byte-pattern",
            lambda r: r.put("docs/a.txt", (" ".join(hx[i:i + 4] for i in range(0, 64, 4)) + "\n").encode()))
    rejects("xxd groups with offsets over two lines", "byte-pattern", lambda r: r.put("docs/a.txt", "".join(
        "%08x: %s\n" % (o, " ".join(hx[i:i + 4] for i in range(o * 2, o * 2 + 32, 4))) for o in (0, 16)).encode()))
    rejects("base64 wrapped at 76 columns", "encoded-blob", lambda r: r.put("docs/a.txt", (
        "\n".join(base64.b64encode(raw * 8).decode()[i:i + 76] for i in range(0, 700, 76)) + "\n").encode()))
    rejects("a 100-character base64 token", "encoded-blob",
            lambda r: r.put("docs/a.txt", (base64.b64encode(raw * 2).decode()[:100] + "\n").encode()))
    rejects("a decimal list of 64 values", "byte-pattern",
            lambda r: r.put("docs/a.txt", (", ".join(str(b) for b in raw) + "\n").encode()))
    rejects("a decimal list in a source file", "byte-pattern",
            lambda r: r.put("src/a.cpp", ("int k[] = {" + ", ".join(str(b) for b in raw[:20]) + "};\n").encode()))
    rejects("31 tokens in a source file (the limit is 15)", "byte-pattern",
            lambda r: r.put("src/a.cpp", ("{" + ", ".join("0x%02X" % b for b in raw[:31]) + "}\n").encode()))
    rejects("a source array with a comment after every second token", "byte-pattern", lambda r: r.put("src/a.cpp", "".join(
        "0x%02X, 0x%02X, // x\n" % (raw[i], raw[i + 1]) for i in range(0, 40, 2)).encode()))
    rejects("spaced tokens in a source string, 31 of them", "byte-pattern",
            lambda r: r.put("tools/a.py", ("p = '" + " ".join("%02X" % b for b in raw[:31]) + "'\n").encode()))
    rejects("three tokens per line over three lines", "byte-pattern",
            lambda r: r.put("docs/a.md", "".join(spaced(raw[i:i + 3]) + "\n" for i in (0, 3, 6)).encode()))
    rejects("tokens separated by four spaces", "byte-pattern", lambda r: r.put("docs/a.md", ("    ".join("%02X" % b for b in raw[:5]) + "\n").encode()))
    rejects("assembler-style 8Bh tokens", "byte-pattern", lambda r: r.put("docs/a.md", ("db " + ", ".join("0%02Xh" % b for b in raw[:5]) + "\n").encode()))
    rejects("0x tokens with no separator", "byte-pattern", lambda r: r.put("docs/a.md", ("".join("0x%02X" % b for b in raw[:4]) + "\n").encode()))
    rejects("nine lines that hold one 0x token each", "byte-pattern",
            lambda r: r.put("docs/a.md", "".join("0x%02X,\n" % b for b in raw[:9]).encode()))
    rejects("hex in UTF-16 text", "binary-blob", lambda r: r.put("docs/a.md", "8B 45 08 33 C0\n".encode("utf-16")))
    accepts("plain two-digit numbers (not byte-like: no hex letter, no prefix)",
            lambda r: r.put("docs/a.md", b"85 17 33 12 90\n"))
    accepts("the hex alphabet and a counting table in a source file",
            lambda r: r.put("src/a.cpp", b'static const char kHex[] = "0123456789ABCDEF";\nint k[] = {' +
                            ", ".join(str(i) for i in range(1, 25)).encode() + b"};\n"))
    accepts("two tokens on each of three prose lines that are not consecutive",
            lambda r: r.put("docs/a.md", ("The pair %s appears.\nSome prose.\nThe pair %s appears.\nMore prose.\nThe pair %s appears.\n"
                                  % (spaced(raw[:2]), spaced(raw[2:4]), spaced(raw[4:6]))).encode()))

    # --- Review: the gate scans what would be committed ---
    def staged_then_cleaned(r):
        r.put("docs/a.md", ("see " + spaced(data[:8]) + "\n").encode())
        r.put("docs/a.md", b"clean now\n", add=False)
    out = rejects("bytes staged and then rewritten clean in the work tree", "byte-pattern", staged_then_cleaned)
    check("[staged blob]" in out, "the finding says it is the staged blob")

    def staged_then_deleted(r):
        r.put("docs/a.md", ("see " + spaced(data[:8]) + "\n").encode())
        os.remove(os.path.join(r.root, "docs/a.md"))
    out = rejects("bytes staged and then deleted in the work tree", "byte-pattern", staged_then_deleted)
    check(": missing-file:" in out, "the deletion is also reported as a missing file")

    def committed_then_deleted(r):
        r.put("docs/gone.md", b"x\n")
        r.commit()
        os.remove(os.path.join(r.root, "docs/gone.md"))
    rejects("a committed file gone from disk and not staged (a missing file is a failure)", "missing-file", committed_then_deleted)

    def committed_bytes_cleaned(r):
        r.put("docs/a.md", ("see " + spaced(data[:8]) + "\n").encode())
        r.commit()
        r.put("docs/a.md", b"clean now\n", add=False)
    accepts("bytes only in HEAD, work tree clean, nothing staged (history is not this gate's to rewrite)", committed_bytes_cleaned)

    def committed_then_edited(r):
        r.put("docs/a.md", b"clean\n")
        r.commit()
        r.put("docs/a.md", ("see " + spaced(data[:8]) + "\n").encode(), add=False)
    rejects("bytes added to a committed file in the work tree only", "byte-pattern", committed_then_edited)

    # The user's git configuration and excludes cannot change the file set.
    repo = Repo()
    try:
        with tempfile.TemporaryDirectory(prefix="nobytes-home-") as home:
            os.makedirs(os.path.join(home, ".config", "git"))
            with open(os.path.join(home, ".gitconfig"), "w") as fh:
                fh.write("[core]\n\texcludesFile = " + os.path.join(home, "ignore") + "\n")
            for f in (os.path.join(home, "ignore"), os.path.join(home, ".config", "git", "ignore")):
                with open(f, "w") as fh:
                    fh.write("*.md\n")
            os.makedirs(os.path.join(repo.root, ".git", "info"), exist_ok=True)
            with open(os.path.join(repo.root, ".git", "info", "exclude"), "w") as fh:
                fh.write("hidden/\n")
            repo.put("docs/a.md", ("see " + spaced(data[:8]) + "\n").encode(), add=False)
            repo.put("hidden/b.txt", ("see " + spaced(data[:8]) + "\n").encode(), add=False)
            rc, out = repo.gate(env=dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config")))
            check(rc == 1 and "docs/a.md" in out and "hidden/b.txt" in out,
                  "global excludes and .git/info/exclude cannot hide an untracked file (exit %d)" % rc)
    finally:
        repo.close()

    if hasattr(os, "geteuid") and os.geteuid() != 0:
        repo = Repo()
        try:
            repo.put("docs/a.md", b"x\n", add=False)
            os.chmod(os.path.join(repo.root, "docs/a.md"), 0)
            rc, out = repo.gate()
            check(rc == 2 and "cannot read" in out, "an unreadable file is an error, exit 2, not a finding (exit %d)" % rc)
            os.chmod(os.path.join(repo.root, "docs/a.md"), stat.S_IRUSR | stat.S_IWUSR)
        finally:
            repo.close()
    else:
        print("skip  unreadable-file control (running as root)")


    # --- Second review, I-1: the allow-list is a control, not a rubber stamp ---
    arr20 = ("static const unsigned char k[] = {" + ", ".join("0x%02X" % b for b in data[:20]) + "};\n").encode()
    a20 = bytes(data[:20]).hex()
    # 1. keyed on path and content: the same bytes in another file are not exempt.
    out = rejects("a listed array copied to another file under tests/", "byte-pattern",
                  lambda r: (r.put("tests/a.cpp", arr20), r.put("tests/b.cpp", arr20),
                             r.put(ALLOW, allow_line("tests/a.cpp", a20, ARR).encode())))
    check("tests/b.cpp" in out and "tests/a.cpp:" not in out, "only the copy is reported, the listed file is exempt")
    rejects("a listed digest copied to another document", "byte-pattern",
            lambda r: (r.put("docs/a.md", ("SHA-256 " + d64 + "\n").encode()), r.put("docs/b.md", ("SHA-256 " + d64 + "\n").encode()),
                       r.put(ALLOW, allow_line("docs/a.md", d64, PROV).encode())))
    # 2. a stale entry fails the gate.
    rejects("an allow-list entry that matches nothing (stale)", "stale-allow",
            lambda r: (r.put("tests/a.cpp", b"int x;\n"), r.put(ALLOW, allow_line("tests/a.cpp", a20, ARR).encode())))
    rejects("an allow-list entry for a file that does not exist", "stale-allow",
            lambda r: r.put(ALLOW, allow_line("tests/gone.cpp", a20, ARR).encode()))
    out = rejects("a listed fixture that was edited (the old line goes stale, the new bytes fail)", "stale-allow",
                  lambda r: (r.put("tests/a.cpp", arr20.replace(b"0x%02X" % data[19], b"0x%02X" % (data[19] ^ 1))),
                             r.put(ALLOW, allow_line("tests/a.cpp", a20, ARR).encode())))
    check(": byte-pattern:" in out, "the edited fixture is also a finding")
    rejects("an entry for a digest in a document that has no label (the entry is not applied)", "stale-allow",
            lambda r: (r.put("docs/a.md", (d64 + "\n").encode()), r.put(ALLOW, allow_line("docs/a.md", d64, PROV).encode())))
    # 3. the list is scanned, and entries have to say where they come from and where they may be.
    rejects("bytes written into an allow-list comment", "byte-pattern",
            lambda r: (r.put("tests/a.cpp", arr20), r.put(ALLOW, allow_line("tests/a.cpp", a20, "our fixture " + spaced(data[:8])).encode())))
    rejects("bytes written into an allow-list header comment", "byte-pattern",
            lambda r: r.put(ALLOW, ("# see " + spaced(data[:8]) + "\n").encode()))
    out = rejects("a labelled digest whose entry names no published source", "byte-pattern",
                  lambda r: (r.put("docs/a.md", ("SHA-256 " + d64 + "\n").encode()), r.put(ALLOW, allow_line("docs/a.md", d64, "a hash").encode())))
    check("names no published source" in out, "the finding says the provenance is missing")
    out = rejects("a listed array in a production source directory", "byte-pattern",
                  lambda r: (r.put("core/a.cpp", arr20), r.put(ALLOW, allow_line("core/a.cpp", a20, ARR).encode())))
    check("arrays may be listed only under tests/" in out, "the finding says why a production path cannot be listed")
    out = rejects("an unlisted byte array planted in a core/ source file", "byte-pattern",
                  lambda r: r.put("core/spike_minimap.cpp", arr20))
    check("core/spike_minimap.cpp" in out, "the finding names the core/ file")
    rejects("a listed byte array in core/spike_minimap.cpp (no longer a named path)", "byte-pattern",
            lambda r: (r.put("core/spike_minimap.cpp", arr20), r.put(ALLOW, allow_line("core/spike_minimap.cpp", a20, ARR).encode())))
    # Stated limit (docs/build-and-test-notes.md, byte-pattern rule 5, "A run of dword constants"): a 6-digit 0xRRGGBB constant is below the
    # 8-digit dword rule, so a palette written that way is not flagged. This pins the boundary of the
    # dword rule, not a wish to let packed colours through: 6-digit constants are outside the gate's reach.
    accepts("LIMIT: a list of packed 6-digit 0xRRGGBB constants in core/ is not a dword run",
            lambda r: r.put("core/a.cpp", b"static const unsigned k[4] = {\n    0x3C8C3C, 0xC8B464, 0xE6D28C, 0x78A050,\n    0xF0F0F0, 0x8C6E50, 0x646464, 0xA05050,\n};\n"))
    dws = ["0x%08X" % int.from_bytes(lcg(31 + i, 4), "little") for i in range(8)]
    rejects("a pasted run of 4 dword constants in core/", "byte-pattern",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {\n    " + ", ".join(dws[:4]) + ",\n};\n").encode()))
    rejects("a pasted run of 8 dwords over several lines in core/", "byte-pattern",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {\n    " + ", ".join(dws[:4]) + ",\n    " + ", ".join(dws[4:]) + ",\n};\n").encode()))
    rejects("a pasted run of 4 assembler dwords (h suffix) in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", ("dd " + ", ".join("%sh" % d[2:] if d[2].isdigit() else "0%sh" % d[2:] for d in dws[:4]) + "\n").encode()))
    accepts("3 dword constants in core/ (below the run of 4)",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {" + ", ".join(dws[:3]) + "};\n").encode()))
    accepts("4 dword constants separated by code, not a run, in core/",
            lambda r: r.put("core/a.cpp", ("unsigned a = " + dws[0] + "; unsigned b = " + dws[1] + "; unsigned c = " + dws[2] + "; unsigned d = " + dws[3] + ";\n").encode()))
    accepts("a run of 4 dwords listed under tests/",
            lambda r: (r.put("tests/a.cpp", ("static const unsigned k[] = {" + ", ".join(dws[:4]) + "};\n").encode()),
                       r.put(ALLOW, allow_line("tests/a.cpp", "".join(d[2:] for d in dws[:4]), ARR).encode())))
    # A C integer suffix does not hide a dword (u, U, l, L and their pairs), a comment between
    # constants does not break the run, and a dump that prints bare 8-digit words is caught.
    for suffix in ("u", "U", "l", "L", "ul", "UL", "ull", "ULL", "lu", "LLU"):
        rejects("a run of 4 dwords with the C suffix '%s' in core/" % suffix, "byte-pattern",
                lambda r, suffix=suffix: r.put("core/a.cpp", ("static const unsigned k[] = {" + ", ".join(d + suffix for d in dws[:4]) + "};\n").encode()))
    # Review fix-ups (2026-12-01): the MSVC suffix, the digit separator and #define lines count too.
    for suffix in ("i64", "I64", "ui64", "UI64"):
        rejects("a run of 4 dwords with the MSVC suffix '%s' in core/" % suffix, "byte-pattern",
                lambda r, suffix=suffix: r.put("core/a.cpp", ("static const unsigned long long k[] = {" + ", ".join(d + suffix for d in dws[:4]) + "};\n").encode()))
    rejects("a run of 4 dwords with a C++14 digit separator inside each in core/", "byte-pattern",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {" + ", ".join(d[:6] + "'" + d[6:] for d in dws[:4]) + "};\n").encode()))
    rejects("a run of 4 dwords joined by quotes in core/", "byte-pattern",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {" + "'".join(dws[:4]) + "};\n").encode()))
    rejects("4 #define lines of dword constants in core/", "byte-pattern",
            lambda r: r.put("core/a.h", "".join("#define K%d %su\n" % (n, d) for n, d in enumerate(dws[:4])).encode()))
    accepts("3 #define lines of dword constants in core/ (below the run of 4)",
            lambda r: r.put("core/a.h", "".join("#define K%d %su\n" % (n, d) for n, d in enumerate(dws[:3])).encode()))
    accepts("4 #define lines of dword constants listed under tests/",
            lambda r: (r.put("tests/a.h", "".join("#define K%d %su\n" % (n, d) for n, d in enumerate(dws[:4])).encode()),
                       r.put(ALLOW, allow_line("tests/a.h", "".join(d[2:] for d in dws[:4]), ARR).encode())))
    accepts("3 suffixed dwords in core/ (below the run of 4)",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {" + ", ".join(d + "u" for d in dws[:3]) + "};\n").encode()))
    rejects("a run of 4 dwords with a line comment on each line in core/", "byte-pattern",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {\n" + "".join("    %s,  // entry %d\n" % (d, n) for n, d in enumerate(dws[:4])) + "};\n").encode()))
    rejects("a run of 4 dwords with block comments between them in core/", "byte-pattern",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {" + ", /* x */ ".join(dws[:4]) + "};\n").encode()))
    rejects("a run of 4 dwords with a hash comment on each line in hook/", "byte-pattern",
            lambda r: r.put("hook/a.py", ("K = [\n" + "".join("    %s,  # entry %d\n" % (d, n) for n, d in enumerate(dws[:4])) + "]\n").encode()))
    accepts("a run of 3 dwords whose trailing comment names a fourth in core/",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {" + ", ".join(dws[:3]) + "};  // see " + dws[3] + "\n").encode()))
    accepts("LIMIT: a comment over 200 characters between dwords breaks the run in core/",
            lambda r: r.put("core/a.cpp", ("static const unsigned k[] = {" + dws[0] + ", " + dws[1] + ", // " + "x" * 210 + "\n    " + dws[2] + ", " + dws[3] + "};\n").encode()))
    accepts("4 dwords with a comment and code between them in core/ (not a run)",
            lambda r: r.put("core/a.cpp", ("unsigned a = " + dws[0] + ", b = " + dws[1] + ";  // x\nint f();\nunsigned c = " + dws[2] + ", d = " + dws[3] + ";\n").encode()))
    accepts("a run of 4 suffixed dwords listed under tests/",
            lambda r: (r.put("tests/a.cpp", ("static const unsigned k[] = {" + ", ".join(d + "u" for d in dws[:4]) + "};\n").encode()),
                       r.put(ALLOW, allow_line("tests/a.cpp", "".join(d[2:] for d in dws[:4]), ARR).encode())))
    rejects("a suffixed run of 4 dwords listed for core/ (arrays are not listable there)", "byte-pattern",
            lambda r: (r.put("core/a.cpp", ("static const unsigned k[] = {" + ", ".join(d + "u" for d in dws[:4]) + "};\n").encode()),
                       r.put(ALLOW, allow_line("core/a.cpp", "".join(d[2:] for d in dws[:4]), ARR).encode())))
    xw = [lcg(41 + i, 4).hex() for i in range(12)]
    xw[0] = "8b55ec83"                                          # a letter whatever the generator gives
    xxd = "".join("%08x: %s  ........\n" % (16 * n, " ".join(xw[4 * n:4 * n + 4])) for n in range(3))
    rejects("a pasted xxd -g4 dump of 3 lines in a document", "byte-pattern", lambda r: r.put("docs/a.md", xxd.encode()))
    rejects("a pasted xxd -g4 dump of 3 lines in core/", "byte-pattern", lambda r: r.put("core/a.cpp", ("/*\n" + xxd + "*/\n").encode()))
    rejects("one xxd -g4 line (an offset and four dwords) in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", xxd.splitlines()[0].encode() + b"\n"))
    rejects("a pasted objdump -s dump of 2 lines in a document", "byte-pattern",
            lambda r: r.put("docs/a.md", ("".join(" %04x %s  ........\n" % (0x1000 + 16 * n, " ".join(xw[4 * n:4 * n + 4])) for n in range(2))).encode()))
    rejects("a pasted xxd -g4 -c4 dump of 3 lines (an offset and one dword each)", "byte-pattern",
            lambda r: r.put("docs/a.md", ("".join("%08x: %s  ....\n" % (4 * n, xw[n]) for n in range(3))).encode()))
    rejects("4 bare 8-digit hex words in prose", "byte-pattern",
            lambda r: r.put("docs/a.md", ("the words " + " ".join(xw[:4]) + " follow\n").encode()))
    accepts("3 bare 8-digit hex words in prose (below the run of 4)",
            lambda r: r.put("docs/a.md", ("the words " + " ".join(xw[:3]) + " follow\n").encode()))
    accepts("2 lines of an xxd -g4 -c4 dump (below 3 lines)",
            lambda r: r.put("docs/a.md", ("".join("%08x: %s  ....\n" % (4 * n, xw[n]) for n in range(2))).encode()))
    accepts("a column of 4 bare 8-digit decimal numbers (no hex letter)",
            lambda r: r.put("docs/a.md", b"ids 20261201 20261202 20261203 20261204\n"))
    accepts("a labelled, listed SHA-256 digest in a document that also names 2 bare words",
            lambda r: (r.put("docs/a.md", ("SHA-256 of the file: " + d64 + "\nimages " + xw[1] + " and " + xw[2] + "\n").encode()),
                       r.put(ALLOW, allow_line("docs/a.md", d64, PROV).encode())))
    accepts("a bare-word run listed under tests/",
            lambda r: (r.put("tests/a.cpp", ("// " + " ".join(xw[:4]) + "\n").encode()),
                       r.put(ALLOW, allow_line("tests/a.cpp", "".join(xw[:4]), ARR).encode())))
    accepts("a listed array in a path that RULES names (hook/lde.h)",
            lambda r: (r.put("hook/lde.h", arr20), r.put(ALLOW, allow_line("hook/lde.h", a20, "public opcode encodings in a comment").encode())))
    rejects("a listed decimal list is never exempt", "byte-pattern",
            lambda r: (r.put("tests/a.cpp", ("int k[] = {" + ", ".join(str(b) for b in raw[:20]) + "};\n").encode()),
                       r.put(ALLOW, allow_line("tests/a.cpp", "".join("%02x" % b for b in raw[:20]), ARR).encode())))
    # 4. --suggest-allow prints file:line and a size, never an entry or a key.
    repo = Repo()
    try:
        repo.put("tests/a.cpp", arr20)
        repo.put("docs/a.md", ("SHA-256 " + d64 + "\n").encode())
        proc = subprocess.run([sys.executable, "-I", TOOL, "--root", repo.root, "--suggest-allow"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        text = proc.stdout.decode()
        listable = [ln for ln in text.splitlines() if ln.startswith("LISTABLE ")]
        check(proc.returncode == 1 and len(listable) == 2 and listable[0].startswith("LISTABLE docs/a.md:1  hex string of 64 digits")
              and listable[1].startswith("LISTABLE tests/a.cpp:1  run of 20"), "--suggest-allow prints file:line and the size (%s)" % listable)
        check(not re.search(r"[0-9a-f]{40}", "\n".join(listable)) and not any("  # " in ln for ln in listable),
              "--suggest-allow prints no key and no ready-to-paste line")
    finally:
        repo.close()
    # --digest-of gives the content half of the key from the text a reviewer read.
    for text in (a20, "0x" + a20, ", ".join("0x%02X" % b for b in data[:20]), spaced(data[:20])):
        proc = subprocess.run([sys.executable, "-I", TOOL, "--digest-of"], input=text.encode(), stdout=subprocess.PIPE)
        check(proc.returncode == 0 and proc.stdout.decode().strip() == digest_key(a20), "--digest-of reads %r..." % text[:12])

    # --- Second review, M-4: every stage of an unmerged entry is judged ---
    def put_stages(r, rel, stages):
        entries = ""
        for stage, content in stages:
            oid = subprocess.run(["git", "-C", r.root, "hash-object", "-w", "--stdin"], input=content, env=GITENV,
                                 stdout=subprocess.PIPE, check=True).stdout.decode().strip()
            entries += "100644 %s %d\t%s\n" % (oid, stage, rel)
        subprocess.run(["git", "-C", r.root, "update-index", "--index-info"], input=entries.encode(), env=GITENV, check=True)
        os.makedirs(os.path.dirname(os.path.join(r.root, rel)), exist_ok=True)
        with open(os.path.join(r.root, rel), "wb") as fh:
            fh.write(stages[-1][1])
    risky, clean = ("see " + spaced(data[:8]) + "\n").encode(), b"clean\n"
    out = rejects("bytes in stage 2 of an unmerged entry, a clean stage 3", "byte-pattern",
                  lambda r: put_stages(r, "docs/a.md", [(1, clean), (2, risky), (3, clean)]))
    check("[staged blob]" in out, "the unmerged blob is reported as staged")
    rejects("bytes in stage 1 of an unmerged entry", "byte-pattern",
            lambda r: put_stages(r, "docs/a.md", [(1, risky), (2, clean), (3, clean)]))
    accepts("an unmerged entry whose three stages are clean",
            lambda r: put_stages(r, "docs/a.md", [(1, clean), (2, clean), (3, clean)]))

    # --- the graph state file (owner decision 2026-12-01): digests of the pinned documents ---
    gd64, gother = lcg(51, 32).hex(), lcg(52, 32).hex()
    gpath = "docs/graphs/g/graph.state.json"
    good = graph_state([graph_pin(gd64), graph_pin(gd64, unit="docs/a.md"), graph_pin(gother)])
    accepts("a graph state file whose pins hold labelled digests, with no allow-list line",
            lambda r: r.put(gpath, good.encode()))
    accepts("a graph state file in a staged-then-committed repository",
            lambda r: (r.put(gpath, good.encode()), r.commit()))
    rejects("a graph state file with an extra hex-carrying key", "byte-pattern",
            lambda r: r.put(gpath, graph_state([graph_pin(gd64, note=gother)]).encode()))
    rejects("the same content at another path", "byte-pattern", lambda r: r.put("docs/state.json", good.encode()))
    rejects("a graph state file with malformed JSON", "graph-state", lambda r: r.put(gpath, good[:-12].encode()))
    rejects("an empty graph state file", "graph-state", lambda r: r.put(gpath, b""))
    rejects("a graph state file with a duplicate key", "graph-state",
            lambda r: r.put(gpath, good.replace('"graph":', '"graph": "x", "graph":', 1).encode()))
    rejects("a graph state file with an absolute unit", "byte-pattern",
            lambda r: r.put(gpath, graph_state([graph_pin(gd64, unit="/etc/a.md")]).encode()))
    rejects("a graph state file with a .. unit", "byte-pattern",
            lambda r: r.put(gpath, graph_state([graph_pin(gd64, unit="../a.md")]).encode()))
    rejects("a graph state file with an upper-case digest", "byte-pattern",
            lambda r: r.put(gpath, graph_state([graph_pin(gd64.upper())]).encode()))
    rejects("hex in a staged graph state file that is then rewritten clean", "byte-pattern",
            lambda r: (r.put(gpath, graph_state([graph_pin(gd64, note=gother)]).encode()), r.put(gpath, good.encode(), add=False)))

    golden()

    # --- environment errors exit 2, never 0 ---
    with tempfile.TemporaryDirectory(prefix="nobytes-") as plain:
        proc = subprocess.run([sys.executable, "-I", TOOL, "--root", plain], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        check(proc.returncode == 2, "a directory that is not a git work tree is an error, exit 2 (exit %d)" % proc.returncode)

    # --- the output never repeats the matched bytes ---
    repo = Repo()
    try:
        repo.put("docs/a.md", ("see " + spaced(data[:8]) + "\n").encode())
        rc, out = repo.gate()
        check(rc == 1 and spaced(data[:8]) not in out and data[:8].hex().upper() not in out.upper(),
              "a finding does not echo the bytes it found")
    finally:
        repo.close()

    print("%d failure(s)" % FAILURES)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
