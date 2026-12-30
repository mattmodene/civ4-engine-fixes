#!/usr/bin/env python3
"""tools/check-nobytes.py

Purpose: the repository-wide no-bytes gate (CML-002 items 6 and 9). Fails when the
         committed file set holds anything CML-002 says is never published:
         byte-pattern text, binary blobs, raw signatures, PDBs and symbol maps,
         dumps, built binaries and disassembly. It extends `check-signatures`
         (tools/hash-signature.py), which checks the windows inside `.sighash`
         files; this gate checks everything else, and that `.sighash` files sit
         where `check-signatures` looks.
Authors: Matt Modene (@mattmodene)

Usage (from the repository root):
  python3 -I -B tools/check-nobytes.py [--root DIR]
  python3 -I -B tools/check-nobytes.py --rules-hash     # print the rule-set id
  python3 -I -B tools/check-nobytes.py --list-rules     # print the rules as JSON
  python3 -I -B tools/check-nobytes.py --body-hash      # print the id of this file's own logic
  python3 -I -B tools/check-nobytes.py --suggest-allow  # file:line and size of each listable finding
  python3 -I -B tools/check-nobytes.py --digest-of      # stdin: hex or byte tokens -> the key's content half

Which files: what would be committed, taken from git plumbing. Every path in the
index is scanned as the staged blob (`git cat-file --batch`) and, when the work-tree
file differs, as the work-tree file too; every untracked file that `.gitignore` does
not ignore is scanned from disk. So bytes that were staged and then deleted or
cleaned in the work tree still fail, and a path that is in the index but not on disk
is a finding (`missing-file`), not a note. A git-ignored file is never scanned: that
is how the local raw-signature location (`*.rawsig`, `*.sig`, `signatures.local/`)
stays local. The gate also proves the ignore rules still cover those locations, so a
stray `git add .` cannot take them.

The file set does not depend on the user's git configuration: git runs with the
global and system config disabled (GIT_CONFIG_GLOBAL and GIT_CONFIG_NOSYSTEM),
`core.excludesFile` pointed at the null device (so the XDG default is not read), and
the untracked listing uses `--exclude-per-directory=.gitignore` alone, not
`--exclude-standard`, so neither the user's global excludes nor `.git/info/exclude`
can hide a file. (The `check-ignore` probes of the ignore contract still read
`.git/info/exclude`; there is no switch for that.)

Output never repeats the matched text: a finding names the file, the line, the
kind and a size, never the bytes, and never a ready-to-paste allow-list line.

The allow-list (tools/nobytes-digests.txt) is a reviewed control, not a convenience.
One line per exemption: `<path>  <SHA-256 of the normalised hex>  # <source>`. An entry is
keyed on the path AND the content: it exempts that content in that file only. Three
more rules make it hold:
  - an entry that no finding candidate matches (the fixture was edited or removed, the
    file moved) is a finding, `stale-allow`, so the list is exactly what is exempt now;
  - a labelled digest needs provenance wording in the entry's comment (the published
    source: NIST FIPS 180-4, RFC, hashlib, sha256sum of, published by); a byte array,
    group line or non-digest hex string is exempt only under `tests/` or in the short
    named list RULES["allow_list"]["array_paths"], never in a production source
    directory; decimal lists are never exempt;
  - the list file's own text, comments included, is scanned like any other text (only
    each entry's 64-digit key is blanked), so bytes cannot ride in a comment.
`--suggest-allow` prints only `file:line` and the size of what it found; a human opens
the source, reads it, and writes the entry. `--digest-of` (bytes on stdin) prints the
content half of the key. The review procedure is in docs/build-and-test-notes.md.

The graph state file (owner decision 2026-12-01): `docs/graphs/<graph>/graph.state.json` is written
by the graph-manager tool and committed by convention; each pin is `{pinnedAt, record, sha256, unit}`
and its `sha256` is the content hash of the repository document named in `unit`. Those values are
accepted as labelled digests, with no allow-list line, only when the path matches, the file parses as
JSON (no duplicate key) of exactly that shape, every `sha256` is 64 lower-case hex digits and every
`unit` is a relative repository path (RULES["graph_state"]). Anything else in the file, and the same
content at another path, is judged by the normal rules; a file at that path that does not parse is a
finding (`graph-state`).

The rule-set id (`--rules-hash`) is the SHA-256 of the RULES table below, which holds
every number, regular expression and decision string. The civ4-engine-fixes
repository does not carry a copy of its own: it vendors this file, byte for byte,
under vendor/loader/tools/ at a pinned loader release with a recorded SHA-256 that
its build recomputes (CEF-001 item 6; CML-002 item 6). The id printed here is therefore the id there, by construction. Both
test files still pin the rule-set id, a hash of this file's body (everything from
the first import on, EXPECTED_BODY_HASH; `make nobytes-rules-hash` prints it) and
the verdicts of one generated golden corpus (EXPECTED_CORPUS_HASH), so logic that
drifts outside RULES fails the tests of either repository. An edit to this file is
made here and re-vendored there as one explicit change that moves those three pins
in the other repository's test with it.

Exit status: 0 clean; 1 one or more findings; 2 usage or environment error
(including an unreadable file).
"""

import argparse
import bisect
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

# The rules, in one place. Changing anything here changes the rule-set id.
RULES = {
    "version": 6,
    # File kinds that are never committed, by (lower-cased) file-name suffix.
    "forbidden_suffixes": {
        "raw-signature": [".rawsig", ".sig"],
        "pdb-or-symbol-map": [".pdb", ".pdbmap", ".symmap"],
        "map-file": [".map"],
        "dump": [".dmp", ".mdmp"],
        "binary-artifact": [".a", ".bin", ".dll", ".exe", ".fpk", ".hex", ".lib", ".o", ".obj"],
        "disassembly": [".asm", ".disasm", ".hexdump", ".i64", ".idb", ".lst", ".objdump", ".til"],
        "local-only": [".local"],
    },
    # File kinds that a suffix cannot name, by a pattern over the (lower-cased) file name: the temporary
    # that the map tool writes and renames over the map (`<map>.tmp-<pid>-<try>`, tools/civml-pdbmap.cpp),
    # which a killed run can leave behind.
    "forbidden_name_patterns": {
        "map-file": r"\.map\.tmp-[0-9]+-[0-9]+\Z",
    },
    # Directory names that are local-only wherever they occur in a path.
    "forbidden_dir_components": [".local", "signatures.local", "work"],
    # Leading bytes of well-known binary formats (decimal), checked before anything else.
    "magic": {
        "elf-image": [127, 69, 76, 70],
        "gzip": [31, 139],
        "minidump": [77, 68, 77, 80],
        "pdb": "Microsoft C/C++ MSF",
        "zip": [80, 75, 3, 4],
    },
    # A hashed signature file: its suffix, the one directory tree it may live in (the tree
    # `make check-signatures` checks), and the one line grammar whose `mask=` and `sha256=`
    # values are hashes by construction (docs/sighash-format.md). A line outside the grammar
    # is scanned like any other text.
    "sighash": {
        "suffix": ".sighash",
        "root": "signatures",
        "line": r"^(window rva=0x[0-9A-F]{8} length=[0-9]{1,4} mask=)([0-9A-F]+)( sha256=)([0-9a-f]{64})((?: ; .*)?)$",
    },
    # The graph-manager's state file (owner decision 2026-12-01): `docs/graphs/<graph>/graph.state.json`
    # is written by a tool and committed by convention. Each pin is `{pinnedAt, record, sha256, unit}`;
    # the `sha256` is the content hash of the repository document named in `unit`. Its values are exempt
    # as labelled digests, without an allow-list line, only when ALL hold: the path is exactly
    # `<root>/<anything>/<file>`; the file is JSON (no duplicate key) of this shape, with top-level keys
    # within `top_keys` (`top_required` present) and every pin's keys within `pin_keys`, each a string;
    # every `sha256` is exactly 64 lower-case hex digits; every `unit` is a relative repository path
    # (not absolute, no `..` component, no backslash, no drive letter); and the text holds no other
    # `"sha256": "<64 hex>"` than the pins' own. Anything else in the file is judged by the normal rules,
    # and a file at that path that does not parse is a finding.
    "graph_state": {
        "root": "docs/graphs",
        "file": "graph.state.json",
        "top_required": ["graph", "pins"],
        "top_keys": ["graph", "pins", "schemaVersion"],
        "pin_keys": ["pinnedAt", "record", "sha256", "unit"],
        "sha256": r"[0-9a-f]{64}",
        "unit_bad": r"^[A-Za-z]:|\\",
        "value": r'("sha256"[ \t\r\n]*:[ \t\r\n]*")([0-9a-f]{64})(")',
    },
    # Source files may hold synthetic byte arrays of our own (CML-002 items 5 and 10),
    # so they get the long-run threshold; every other text file gets the short one.
    "code_suffixes": [".c", ".cc", ".cpp", ".cxx", ".def", ".h", ".hpp", ".mk", ".py", ".rc", ".sh"],
    "code_names": ["Makefile"],
    # The reviewed allow-list: one line per exemption, `<path>  <sha256 of the normalised hex>  # source`.
    # An entry exempts that content in that path only. The list file is scanned like any text; only
    # each entry's 64-digit key is blanked. `array_prefixes` and `array_paths` are the only places a
    # byte array, group line or non-digest hex string may be exempt: our own tests, and the named
    # files below, each with its reason. A labelled digest may be listed in any file but needs a
    # `provenance` match in its comment. Decimal lists are never exempt.
    #   hook/lde.h: its header comment documents the length decoder's x86 subset (public opcode
    #     encodings, not game code); no byte of it is compiled into a DLL.
    #   core/sha256.cpp: the 64 SHA-256 round constants of NIST FIPS 180-4 section 4.2.2, written as
    #     `0x...u` dwords, which the dword rule counts since it reads a C integer suffix; they are the
    #     published algorithm constants, not bytes of the game or of a mod.
    "allow_list": {
        "path": "tools/nobytes-digests.txt",
        "line": r"^(\S+)  ([0-9a-f]{64})  # (\S.*)$",
        "array_prefixes": ["tests/"],
        "array_paths": ["core/sha256.cpp", "hook/lde.h"],
        "provenance": r"NIST FIPS 180-4|RFC [0-9]+|hashlib|sha256sum of|published by",
    },
    "thresholds": {
        # Consecutive byte-like tokens (`8B`, `0x8B`, `\x8B`, `8Bh`, `??`) that make a finding.
        # In a text file a run also needs a prefixed token or a hex letter, so a list
        # of plain two-digit numbers is not a finding. Source files get a longer limit
        # because the gate's own synthetic fixtures are short arrays; a fixture of 16 or
        # more tokens is listed in the allow-list by the hash of its tokens.
        "run_text": 4,
        "run_code": 16,
        # Several short lines of byte tokens: at least `lines_min` consecutive lines that each
        # hold 2 or more tokens, `lines_tokens` tokens in all (the xxd/hexdump, comment-
        # interrupted and 3-per-line spellings that no single-line run reaches).
        "lines_min": 3,
        "lines_tokens": 8,
        # Lines that hold one prefixed byte token and nothing else, this many in a row.
        "lone_lines": 8,
        # A line of at least this many whitespace-separated groups of 2 to 8 hex digits
        # (xxd and hexdump layouts), with at least this many digits in all.
        "hexgroup_groups": 6,
        "hexgroup_digits": 16,
        # A contiguous hex string of at least this many digits (an optional 0x in front)
        # is a finding unless it is all `00`/`FF` (a mask) or a labelled, listed digest.
        "hexrun": 16,
        # Dwords: this many consecutive 8-digit hex constants (`0x8B55EC83`, `0x8B55EC83u`,
        # `8B55EC83h`), as in a disassembler's `dd` output pasted into source: 4 dwords are 16
        # bytes, the same smallest block as `run_code`. A 6-digit `0xRRGGBB` constant is not a dword.
        "dword_run": 4,
        # Bare 8-digit hex words (no `0x`, no suffix), as `xxd -g4` and `objdump -s` print them: one
        # line holding this many in a row (an `xxd -g4` line is its offset and four dwords; an
        # `objdump -s` line is four), or at least `bare_lines_min` consecutive lines that each hold
        # two or more in a row and `bare_lines_words` of them in all (`xxd -g4 -c4` and -c8). A run
        # needs a hex letter, so a column of 8-digit decimal numbers (dates, counters) is not one.
        "bare_run": 4,
        "bare_lines_min": 3,
        "bare_lines_words": 6,
        # Decimal lists: this many integers of 0..255, at least this many distinct, and
        # not an arithmetic progression (a counting table).
        "decimal_count": 16,
        "decimal_distinct": 8,
        # Base64: one token of `b64_single` characters with all three of upper, lower and
        # digit; one of `b64_long` or more with two of the three; or two consecutive lines
        # that are each a single token of `b64_line` or more (a wrapped PEM/MIME body)
        # with the three classes over both.
        "b64_single": 64,
        "b64_long": 100,
        "b64_line": 60,
        # A file over this size is a finding (no committed file here is that large).
        "max_file_bytes": 8388608,
    },
    # Every pattern the decisions use. `%(name)d` is filled from `thresholds`.
    "patterns": {
        "token": r"(?:0x[0-9A-Fa-f]{2}|\\x[0-9A-Fa-f]{2}|[0-9][0-9A-Fa-f]{1,2}[hH]|[0-9A-Fa-f]{2}|\?\?)",
        "before": r"(?<![0-9A-Za-z_\\?])",
        "after": r"(?![0-9A-Za-z_?])",
        # A prefixed token may follow another with no separator at all.
        "joined": r"(?:\\x|0x)[0-9A-Fa-f]{2}",
        "sep_text": r"[ \t,:;\-]{1,8}",
        "sep_code": r"[\s,:;\-]{1,40}",
        # The separator between dword constants in a source file: white space and punctuation as
        # `sep_code`, and a comment in between does not break the run (`// x` to the end of the
        # line, `# x` likewise, `/* x */`; each of up to 200 characters, a longer one breaks the run, which
        # also bounds the work on a long line). A line comment is anchored to its line end so the match
        # cannot stop inside it and read a constant out of the comment.
        "sep_code_dword": r"(?:[\s,:;\-']|//[^\n]{0,200}(?=\n|$)|#[ \t]*define[ \t]+[A-Za-z_][A-Za-z0-9_]*(?:\([^)\n]{0,60}\))?[ \t]*|#[^\n]{0,200}(?=\n|$)|/\*(?:(?!\*/)[\s\S]){0,200}\*/){1,40}",
        # The same between dword constants in a text file (a C++14 digit separator `'` may sit between them).
        "sep_text_dword": r"[ \t,:;\-']{1,8}",
        "prefixed": r"^(?:0x|\\x)",
        # A line that is one prefixed byte token and nothing else (a comment may follow).
        "lone": r"^[ \t]*((?:0x|\\x)[0-9A-Fa-f]{2})[ \t,;]*(?://.*|#.*)?$",
        "hexletter": r"[A-Fa-f]",
        "hexrun": r"(?<![0-9A-Za-z])(?:0x)?[0-9A-Fa-f]{%(hexrun)d,}(?![0-9A-Za-z])",
        "mask": r"(?:00|[Ff][Ff])+",
        "hexgroup": r"(?<![0-9A-Za-z_])[0-9A-Fa-f]{2,8}:?(?![0-9A-Za-z_])",
        "decimal_text": r"(?<![\w.])(?:[0-9]{1,3}[ \t]*[,;][ \t]*){%(decimal_count)d,}[0-9]{1,3}(?![\w.])",
        "decimal_code": r"(?<![\w.])(?:[0-9]{1,3}\s*[,;]\s*){%(decimal_count)d,}[0-9]{1,3}(?![\w.])",
        "hexonly": r"[0-9A-Fa-f]+",
        # One dword constant: exactly 8 hex digits behind `0x` (a C++14 digit separator `'` may sit between
        # two digits), with an optional C integer suffix (`u`, `l`, `ul`, `ull`, `lu` ... in either
        # case) or an MSVC one (`i64`, `ui64`), or an assembler `h` suffix (a leading 0
        # before a letter digit, as `0DEADBEEFh`, or a digit-first `12345678h`). A longer or shorter
        # digit string is not one.
        "dword": r"(?<![0-9A-Za-z_\\])(?:0[xX][0-9A-Fa-f](?:'?[0-9A-Fa-f]){7}(?:[uUlL]{0,3}|[uU]?[iI]64)|0[0-9A-Fa-f]{8}[hH]|[0-9][0-9A-Fa-f]{7}[hH])(?![0-9A-Za-z_])",
        # One bare 8-digit hex word, as a dump prints it (`4d5a9000`); not part of a longer token, so
        # a `0x` constant, a 12-digit id and a 64-digit digest are not one.
        "bare": r"(?<![0-9A-Za-z_\\])[0-9A-Fa-f]{8}(?![0-9A-Za-z_])",
        "b64_token": r"[A-Za-z0-9+/]{%(b64_single)d,}={0,2}",
        "b64_line": r"^[ \t]*([A-Za-z0-9+/]{%(b64_line)d,}={0,2})[ \t]*$",
    },
    # A digest run is exempt only with a whole-word algorithm label of the matching digit
    # count on its own line or the `label_lines` lines before it, and only when the SHA-256
    # of its lower-cased digits is in the allow-list. `\b` is not used so that `sha256_x`
    # and `kSha256` read as labels.
    "digest_labels": {
        "md5": {"digits": 32, "pattern": r"(?<![A-Za-z0-9])md-?5(?![A-Za-z0-9])"},
        "sha1": {"digits": 40, "pattern": r"(?<![A-Za-z0-9])sha-?1(?![A-Za-z0-9])"},
        "sha256": {"digits": 64, "pattern": r"(?<![A-Za-z0-9])sha-?256(?![A-Za-z0-9])"},
        "sha384": {"digits": 96, "pattern": r"(?<![A-Za-z0-9])sha-?384(?![A-Za-z0-9])"},
        "sha512": {"digits": 128, "pattern": r"(?<![A-Za-z0-9])sha-?512(?![A-Za-z0-9])"},
    },
    "label_lines": 20,
    # Strings that spell the hex alphabet carry no data and are never findings.
    "alphabets": ["0123456789abcdef"],
    # The finding texts (decision strings), so the rule-set id covers them too.
    "messages": {
        "suffix": "a file of this kind is never committed (CML-002 items 6 and 9)",
        "dir": "inside the local-only directory '%s'",
        "sighash": "a %s file outside %s/ is not checked by check-signatures",
        "oversize": "%d bytes is over the %d limit",
        "magic": "starts with the %s signature",
        "nul": "contains a NUL byte",
        "utf8": "not valid UTF-8 (offset %d)",
        "run": "run of %d byte-like tokens (limit %d)",
        "lines": "%d consecutive lines of byte-like tokens, %d tokens in all",
        "lone": "%d consecutive lines that each hold one byte token",
        "hexgroup": "line of %d hex groups, %d digits in all",
        "dwords": "run of %d 8-digit hex constants (limit %d)",
        "bare_run": "run of %d bare 8-digit hex words on one line (limit %d)",
        "bare_lines": "%d consecutive lines of bare 8-digit hex words, %d words in all",
        "hexrun_plain": "hex string of %d digits that is neither a mask nor a labelled, listed digest",
        "fixture": " (listable after review: read the source, then see the allow-list review procedure in docs/build-and-test-notes.md)",
        "hexrun_label": "hex string of %d digits with a %s label that has no valid allow-list entry (a line for this path, with provenance wording)",
        "bad_provenance": " [an allow-list entry exists but its comment names no published source]",
        "bad_array_path": " [an allow-list entry exists but arrays may be listed only under tests/ or in the named paths]",
        "decimal": "list of %d decimal values 0..255",
        "b64": "base64-looking token of %d characters",
        "b64_lines": "%d consecutive lines of base64 text",
        "ignore_missing": "'%s' is no longer git-ignored",
        "ignore_forbidden": "'%s' is git-ignored; hashed signatures must stay committable",
        "missing": "the index lists this file but it is not on disk (restore it, or stage the deletion)",
        "allow_line": "not in the allow-list grammar (<path>  <64 hex>  # source)",
        "allow_dup": "duplicate allow-list entry",
        "stale": "allow-list entry matched nothing in its file (the fixture changed or went; delete or re-review the line)",
        "staged": " [staged blob]",
        "graph_state_parse": "a graph state file that does not parse as JSON without a duplicate key (%s)",
    },
    # What `.gitignore` must keep ignoring (probed with `git check-ignore`) and what it
    # must never ignore, so a hashed signature can be committed.
    "ignore_required": [
        ".local/x", "signatures.local/x", "work/x", "x.dmp", "x.local", "x.map", "x.map.tmp-1-0", "x.mdmp",
        "x.pdb", "x.pdbmap", "x.rawsig", "x.sig", "x.symmap",
    ],
    "ignore_forbidden": ["signatures/x/x.sighash"],
}

CANONICAL = json.dumps(RULES, sort_keys=True, separators=(",", ":"))


def rules_hash():
    return hashlib.sha256(CANONICAL.encode("ascii")).hexdigest()


def body_hash():
    """SHA-256 of this file from its first import on (the docstring is the only part that may differ)."""
    with open(__file__, "rb") as fh:
        data = fh.read()
    return hashlib.sha256(data[data.index(b"\nimport argparse\n") + 1:]).hexdigest()


T = RULES["thresholds"]
P = RULES["patterns"]
M = RULES["messages"]
_TOK = P["token"]
_RUN_TEXT = re.compile(P["before"] + _TOK + "(?:" + P["sep_text"] + _TOK + "|" + P["joined"] + ")+" + P["after"])
_RUN_CODE = re.compile(P["before"] + _TOK + "(?:" + P["sep_code"] + _TOK + "|" + P["joined"] + ")+" + P["after"])
_TOKEN = re.compile(_TOK)
_PREFIXED = re.compile(P["prefixed"])
_HEXLETTER = re.compile(P["hexletter"])
_HEXRUN = re.compile(P["hexrun"] % T)
_MASKRUN = re.compile(P["mask"])
_HEXGROUP = re.compile(P["hexgroup"])
_HEXGROUP_LINE = re.compile("(?:" + P["hexgroup"] + r"[ \t]+){%d,}" % (T["hexgroup_groups"] - 1) + P["hexgroup"])
_DECIMAL = {False: re.compile(P["decimal_text"] % T), True: re.compile(P["decimal_code"] % T)}
_HEXONLY = re.compile(P["hexonly"])
_DWORD = P["dword"]
_DWORD_RUN = {False: re.compile(_DWORD + "(?:" + P["sep_text_dword"] + _DWORD + ")+"),
              True: re.compile(_DWORD + "(?:" + P["sep_code_dword"] + _DWORD + ")+")}
_DWORD_FIND = re.compile(_DWORD)
_BARE = P["bare"]
_BARE_RUN = re.compile(_BARE + "(?:" + P["sep_text"] + _BARE + ")*")
_BARE_FIND = re.compile(_BARE)
_B64 = re.compile(P["b64_token"] % T)
_B64_LINE = re.compile(P["b64_line"] % T, re.M)
_SIGHASH_LINE = re.compile(RULES["sighash"]["line"])
_ALLOW_LINE = re.compile(RULES["allow_list"]["line"])
_LABELS = [(name, d["digits"], re.compile(d["pattern"], re.I)) for name, d in sorted(RULES["digest_labels"].items())]


def _kind_by_suffix(name):
    low = name.lower()
    for kind, suffixes in RULES["forbidden_suffixes"].items():
        for s in suffixes:
            if low.endswith(s):
                return kind
    for kind, pattern in RULES["forbidden_name_patterns"].items():
        if re.search(pattern, low):
            return kind
    return None


def check_path(path):
    """Findings from the path alone: forbidden kind or directory, misplaced .sighash."""
    out = []
    parts = path.split("/")
    kind = _kind_by_suffix(parts[-1])
    if kind:
        out.append((0, kind, M["suffix"]))
    for comp in parts[:-1]:
        if comp.lower() in RULES["forbidden_dir_components"]:
            out.append((0, "local-only", M["dir"] % comp))
    sig = RULES["sighash"]
    if parts[-1].lower().endswith(sig["suffix"]) and parts[0] != sig["root"]:
        out.append((0, "misplaced-sighash", M["sighash"] % (sig["suffix"], sig["root"])))
    return out


def _is_code(path):
    name = path.rsplit("/", 1)[-1]
    return name in RULES["code_names"] or name.lower().endswith(tuple(RULES["code_suffixes"]))


def _is_graph_state(path):
    gs = RULES["graph_state"]
    parts = path.split("/")
    return (len(parts) == 4 and "/".join(parts[:2]) == gs["root"] and parts[3] == gs["file"]
            and bool(parts[2]))


def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def _unit_ok(unit):
    gs = RULES["graph_state"]
    return (isinstance(unit, str) and unit != "" and not unit.startswith("/") and "\0" not in unit
            and not re.search(gs["unit_bad"], unit) and ".." not in unit.split("/") and "" not in unit.split("/"))


def graph_state_text(text):
    """(text with the pins' sha256 values blanked or None, parse error text or None) for a graph state file.

    None for the text means no exemption: the normal rules judge the file as it is."""
    gs = RULES["graph_state"]
    try:
        doc = json.loads(text, object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError) as exc:
        return None, type(exc).__name__
    if not isinstance(doc, dict) or set(doc) - set(gs["top_keys"]) or not set(gs["top_required"]) <= set(doc):
        return None, None
    pins = doc["pins"]
    if not isinstance(doc["graph"], str) or not isinstance(pins, list):
        return None, None
    if "schemaVersion" in doc and (type(doc["schemaVersion"]) is not int):
        return None, None
    digests = []
    for pin in pins:
        if not isinstance(pin, dict) or set(pin) - set(gs["pin_keys"]):
            return None, None
        if any(not isinstance(v, str) for v in pin.values()):
            return None, None
        if "sha256" in pin:
            if not re.fullmatch(gs["sha256"], pin["sha256"]) or not _unit_ok(pin.get("unit")):
                return None, None
            digests.append(pin["sha256"])
    rx = re.compile(gs["value"])
    if [m.group(2) for m in rx.finditer(text)] != digests:
        return None, None
    return rx.sub(lambda m: m.group(1) + "0" * 64 + m.group(3), text), None


def _is_sighash(path):
    sig = RULES["sighash"]
    return path.startswith(sig["root"] + "/") and path.lower().endswith(sig["suffix"])


def _norm(tokens):
    """The normalised hex text of byte tokens: lower-case digits, no prefix, no separator."""
    out = []
    for t in tokens:
        if t.startswith(("0x", "\\x")):
            t = t[2:]
        elif t[-1:] in ("h", "H"):
            t = t[:-1]
            t = t[1:] if len(t) == 3 else t
        out.append(t.lower())
    return "".join(out)


def digest_key(hex_text):
    """The allow-list key of a digest or an array: SHA-256 of its lower-case hex digits."""
    return hashlib.sha256(hex_text.lower().encode("ascii")).hexdigest()


def parse_allow_list(text):
    """({(path, key): (line, comment)}, [(line, kind, detail)]) of an allow-list file."""
    entries, bad = {}, []
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.startswith("#"):
            continue
        m = _ALLOW_LINE.match(line)
        if not m:
            bad.append((n, "allow-list", M["allow_line"]))
        elif (m.group(1), m.group(2)) in entries:
            bad.append((n, "allow-list", M["allow_dup"]))
        else:
            entries[(m.group(1), m.group(2))] = (n, m.group(3).strip())
    return entries, bad


def _array_path_ok(path):
    al = RULES["allow_list"]
    return path in al["array_paths"] or path.startswith(tuple(al["array_prefixes"]))


def _magic(value):
    return value.encode("ascii") if isinstance(value, str) else bytes(value)


def _qualifies(code, toks):
    return code or any(_PREFIXED.match(t) or _HEXLETTER.search(t) for t in toks)


def check_content(path, data, allowed=None, used=None):
    """Findings from the bytes of one file: blob signs, then byte-pattern text.

    `allowed` is {(path, key): comment} of the allow-list in force for this file's view of the
    tree; `used`, when given, receives {(path, key): "digest" | "array"} for each entry applied.
    """
    allowed = {} if allowed is None else allowed
    used = {} if used is None else used
    out = []
    if len(data) > T["max_file_bytes"]:
        out.append((0, "oversize", M["oversize"] % (len(data), T["max_file_bytes"])))
        return out
    for kind, magic_bytes in sorted(RULES["magic"].items()):
        if data.startswith(_magic(magic_bytes)):
            out.append((1, "binary-blob", M["magic"] % kind))
            return out
    if b"\0" in data:
        out.append((1, "binary-blob", M["nul"]))
        return out
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        out.append((1, "binary-blob", M["utf8"] % exc.start))
        return out
    if _is_graph_state(path):
        blanked, error = graph_state_text(text)
        if error:
            out.append((1, "graph-state", M["graph_state_parse"] % error))
        elif blanked is not None:
            text = blanked
    if path == RULES["allow_list"]["path"]:
        # The list is scanned like any other text, comments included. Each entry's own 64-digit
        # key is blanked (it is a hash by construction); a line outside the grammar stays whole.
        out += parse_allow_list(text)[1]
        text = "\n".join(_ALLOW_LINE.sub(lambda m: m.group(1) + "  0  # " + m.group(3), ln) for ln in text.split("\n"))
        allowed = {}

    code = _is_code(path)
    if _is_sighash(path):
        text = "\n".join(_SIGHASH_LINE.sub(r"\g<1>00\g<3>0\g<5>", ln) for ln in text.split("\n"))
    lines = text.split("\n")
    starts = [0]
    for ln in lines[:-1]:
        starts.append(starts[-1] + len(ln) + 1)

    def line_of(pos):
        return bisect.bisect_right(starts, pos)

    allow_all = code   # an allow-list entry exempts synthetic arrays in source files only (and only in listed paths)
    provenance = re.compile(RULES["allow_list"]["provenance"])
    covered = set()    # lines already judged by an earlier construct: one fixture, one finding

    def judge(first, last, toks_hex, detail_plain, what):
        """Report one construct unless it is listed (source files) or lies in already-judged lines."""
        span = set(range(first, last + 1))
        if span <= covered:
            return
        covered.update(span)
        key = digest_key(toks_hex)
        detail = detail_plain
        if allow_all:
            if (path, key) not in allowed:
                detail += M["fixture"]
            elif _array_path_ok(path):
                used[(path, key)] = "array"
                return
            else:
                detail += M["bad_array_path"]
        out.append((first, "byte-pattern", detail))

    # 1. runs of byte tokens on one line (text) or across lines (source)
    run_re = _RUN_CODE if code else _RUN_TEXT
    need = T["run_code"] if code else T["run_text"]
    for m in run_re.finditer(text):
        toks = _TOKEN.findall(m.group(0))
        if len(toks) < need or not _qualifies(code, toks):
            continue
        judge(line_of(m.start()), line_of(m.end() - 1), _norm(toks), M["run"] % (len(toks), need - 1), "run")

    # 2. several short lines of byte tokens, and lines of one prefixed token
    per_line = []
    for ln in lines:
        n, toks_all = 0, []
        for m in _RUN_TEXT.finditer(ln):
            toks = _TOKEN.findall(m.group(0))
            if _qualifies(False, toks):
                n += len(toks)
                toks_all += toks
        per_line.append((n, toks_all))
    i = 0
    while i < len(per_line):
        if per_line[i][0] < 2:
            i += 1
            continue
        j, total, allt = i, 0, []
        while j < len(per_line) and per_line[j][0] >= 2:
            total += per_line[j][0]
            allt += per_line[j][1]
            j += 1
        if j - i >= T["lines_min"] and total >= T["lines_tokens"]:
            judge(i + 1, j, _norm(allt), M["lines"] % (j - i, total), "lines")
        i = j
    lone = re.compile(P["lone"])
    i = 0
    while i < len(lines):
        j = i
        while j < len(lines) and lone.match(lines[j]):
            j += 1
        if j - i >= T["lone_lines"]:
            judge(i + 1, j, _norm([lone.match(lines[k]).group(1) for k in range(i, j)]), M["lone"] % (j - i), "lone")
        i = max(j, i + 1)

    # 3. xxd / hexdump groups
    for n, ln in enumerate(lines, 1):
        m = _HEXGROUP_LINE.search(ln)
        if not m:
            continue
        groups = [g.rstrip(":") for g in _HEXGROUP.findall(ln[m.start():])]
        digits = sum(len(g) for g in groups)
        if digits >= T["hexgroup_digits"] and any(_HEXLETTER.search(g) for g in groups):
            judge(n, n, "".join(groups).lower(), M["hexgroup"] % (len(groups), digits), "hexgroup")

    # 4. contiguous hex strings. A digest length needs a whole-word label of that length AND a listed
    # key; any other length in a source file needs a listed key (a synthetic fixture of our own).
    for m in _HEXRUN.finditer(text):
        s = m.group(0)
        digits = s[2:] if s.lower().startswith("0x") else s
        if not _HEXLETTER.search(digits) or _MASKRUN.fullmatch(digits) or digits.lower() in RULES["alphabets"]:
            continue
        ln = line_of(m.start())
        scope = "\n".join(lines[max(0, ln - 1 - RULES["label_lines"]):ln])
        label = next((name for name, nd, rx in _LABELS if nd == len(digits) and rx.search(scope)), None)
        key = digest_key(digits)
        digest_length = len(digits) in {nd for _n, nd, _r in _LABELS}
        comment = allowed.get((path, key))
        if label:
            more = ""
            if comment is not None:
                if provenance.search(comment):
                    used[(path, key)] = "digest"
                    continue
                more = M["bad_provenance"]
            out.append((ln, "byte-pattern", M["hexrun_label"] % (len(digits), label) + more))
        elif code and not digest_length:
            more = M["fixture"]
            if comment is not None:
                if _array_path_ok(path):
                    used[(path, key)] = "array"
                    continue
                more = M["bad_array_path"]
            out.append((ln, "byte-pattern", M["hexrun_plain"] % len(digits) + more))
        else:
            out.append((ln, "byte-pattern", M["hexrun_plain"] % len(digits)))

    # 4b. runs of 8-digit hex constants (pasted `dd` output)
    for m in _DWORD_RUN[code].finditer(text):
        dws = _DWORD_FIND.findall(m.group(0))
        if len(dws) < T["dword_run"]:
            continue
        dws = [d.replace("'", "") for d in dws]
        norm = "".join(d[2:10] if d[:2] in ("0x", "0X") else d[:-1].zfill(8)[-8:] for d in dws).lower()
        judge(line_of(m.start()), line_of(m.end() - 1), norm, M["dwords"] % (len(dws), T["dword_run"] - 1), "dwords")

    # 4c. bare 8-digit hex words (an `xxd -g4` or `objdump -s` dump): a long run on one line, or
    # several consecutive lines that each hold two or more in a row. A run needs a hex letter.
    bare_chains = []
    for ln in lines:
        chains = [_BARE_FIND.findall(m.group(0)) for m in _BARE_RUN.finditer(ln)]
        bare_chains.append([c for c in chains if len(c) >= 2])
    for n, chains in enumerate(bare_chains, 1):
        longest = max(chains, key=len, default=[])
        if len(longest) >= T["bare_run"] and _HEXLETTER.search("".join(longest)):
            judge(n, n, "".join(longest).lower(), M["bare_run"] % (len(longest), T["bare_run"] - 1), "bare")
    i = 0
    while i < len(bare_chains):
        if not bare_chains[i]:
            i += 1
            continue
        j, words = i, []
        while j < len(bare_chains) and bare_chains[j]:
            words += [w for c in bare_chains[j] for w in c]
            j += 1
        if j - i >= T["bare_lines_min"] and len(words) >= T["bare_lines_words"] and _HEXLETTER.search("".join(words)):
            judge(i + 1, j, "".join(words).lower(), M["bare_lines"] % (j - i, len(words)), "bare-lines")
        i = j

    # 5. decimal lists
    for m in _DECIMAL[code].finditer(text):
        vals = [int(v) for v in re.findall(r"[0-9]+", m.group(0))]
        if max(vals) > 255 or len(set(vals)) < T["decimal_distinct"]:
            continue
        if len(set(b - a for a, b in zip(vals, vals[1:]))) == 1:
            continue
        out.append((line_of(m.start()), "byte-pattern", M["decimal"] % len(vals)))

    # 6. base64
    for m in _B64.finditer(text):
        s = m.group(0)
        if _HEXONLY.fullmatch(s):
            continue            # a hex string is the hex rule's, not a second finding
        classes = sum(1 for rx in ("[a-z]", "[A-Z]", "[0-9]") if re.search(rx, s))
        if classes == 3 or (len(s) >= T["b64_long"] and classes >= 2):
            out.append((line_of(m.start()), "encoded-blob", M["b64"] % len(s)))
    run_start, run_text = None, ""
    for n, ln in enumerate(lines + [""], 1):
        mm = _B64_LINE.match(ln)
        if mm:
            if run_start is None:
                run_start, run_text = n, ""
            run_text += mm.group(1)
            continue
        if run_start is not None and n - run_start >= 2:
            classes = sum(1 for rx in ("[a-z]", "[A-Z]", "[0-9]") if re.search(rx, run_text))
            if classes == 3:
                out.append((run_start, "encoded-blob", M["b64_lines"] % (n - run_start)))
        run_start = None
    return out


class GateError(Exception):
    """An environment problem (not a finding): exit 2."""


_GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}


def _git(root, args, check=True, stdin=None):
    git = shutil.which("git")
    if not git:
        raise GateError("git is not on PATH; the gate takes its file set from git")
    env = dict(os.environ)
    env.update(_GIT_ENV)
    proc = subprocess.run([git, "-C", root, "-c", "core.quotepath=off", "-c", "core.excludesFile=" + os.devnull] + args,
                          input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if check and proc.returncode != 0:
        raise GateError("git %s failed: %s" % (" ".join(args), proc.stderr.decode("utf-8", "replace").strip()))
    return proc


def file_set(root):
    """({path: [(mode, oid), ...]} for the index, [untracked, not-ignored paths])."""
    top = _git(root, ["rev-parse", "--show-toplevel"]).stdout.decode("utf-8").strip()
    if os.path.realpath(top) != os.path.realpath(root):
        raise GateError("--root is not the top of a git work tree")
    staged = {}
    for rec in _git(root, ["ls-files", "-s", "-z"]).stdout.decode("utf-8").split("\0"):
        if rec:
            meta, path = rec.split("\t", 1)
            mode, oid, _stage = meta.split(" ")
            staged.setdefault(path, []).append((mode, oid))
    raw = _git(root, ["ls-files", "-z", "--others", "--exclude-per-directory=.gitignore"]).stdout
    untracked = sorted(p for p in raw.decode("utf-8").split("\0") if p)
    return staged, untracked


def _head_oids(root):
    """{path: oid} of HEAD's tree; empty before the first commit."""
    proc = _git(root, ["ls-tree", "-r", "-z", "HEAD"], check=False)
    out = {}
    if proc.returncode == 0:
        for rec in proc.stdout.decode("utf-8").split("\0"):
            if rec:
                meta, path = rec.split("\t", 1)
                out[path] = meta.split(" ")[2]
    return out


def staged_blobs(root, staged):
    """{oid: bytes} for every regular-file blob of the index (one `git cat-file --batch`)."""
    oids = sorted({oid for ents in staged.values() for mode, oid in ents if mode not in ("120000", "160000")})
    if not oids:
        return {}
    out = _git(root, ["cat-file", "--batch"], stdin=("\n".join(oids) + "\n").encode("ascii")).stdout
    blobs, pos = {}, 0
    for oid in oids:
        eol = out.index(b"\n", pos)
        head = out[pos:eol].split()
        if len(head) != 3 or head[1] != b"blob":
            raise GateError("git cat-file could not read blob %s" % oid)
        size = int(head[2])
        blobs[oid] = out[eol + 1:eol + 1 + size]
        pos = eol + 1 + size + 1
    return blobs


def _read(full, rel):
    try:
        with open(full, "rb") as fh:
            return fh.read(T["max_file_bytes"] + 1)
    except OSError as exc:
        raise GateError("cannot read %s: %s" % (rel, exc.strerror or type(exc).__name__))


def check_ignore_contract(root):
    out = []
    for probe in RULES["ignore_required"]:
        if _git(root, ["check-ignore", "-q", "--no-index", "--", probe], check=False).returncode != 0:
            out.append((0, "ignore-contract", M["ignore_missing"] % probe))
    for probe in RULES["ignore_forbidden"]:
        if _git(root, ["check-ignore", "-q", "--no-index", "--", probe], check=False).returncode == 0:
            out.append((0, "ignore-contract", M["ignore_forbidden"] % probe))
    return out


def _allowed(view, allow_path):
    """{(path, key): (line, comment)} of one view ({path: bytes}); a malformed list is a finding, not a crash."""
    data = view.get(allow_path)
    if data is None:
        return {}
    try:
        return parse_allow_list(data.decode("utf-8"))[0]
    except UnicodeDecodeError:
        return {}


def run(root):
    findings = []
    staged, untracked = file_set(root)
    blobs = staged_blobs(root, staged)
    allow_path = RULES["allow_list"]["path"]
    work = {}   # the work-tree file of every path that is not a symlink or a directory
    for rel in sorted(set(staged) | set(untracked)):
        full = os.path.join(root, rel)
        if os.path.islink(full):
            continue
        if os.path.isfile(full):
            work[rel] = _read(full, rel)
    # The blobs the next commit could take. A plain entry whose blob equals HEAD's is already
    # committed and is judged as the work-tree file only; one that differs (a staged change or a
    # new file) is judged as staged, whatever the work tree holds. Every stage of an unmerged
    # entry (stages 1 to 3) is judged, whatever HEAD holds.
    head = _head_oids(root)
    index_all = {}
    index_items = []
    for rel, ents in sorted(staged.items()):
        regular = [(m, o) for m, o in ents if m not in ("120000", "160000") and o in blobs]
        if regular:
            index_all[rel] = blobs[regular[-1][1]]
        if len(ents) > 1:
            index_items += [(rel, blobs[o]) for _m, o in regular]
        elif regular and head.get(rel) != regular[-1][1]:
            index_items.append((rel, blobs[regular[-1][1]]))
    every = sorted(set(staged) | set(untracked))
    for rel in every:
        findings += [(rel,) + f for f in check_path(rel)]
        if rel in staged and rel not in work and not os.path.islink(os.path.join(root, rel)):
            findings.append((rel, 0, "missing-file", M["missing"]))
    scanned = 0
    used = {}
    work_entries = _allowed(work, allow_path)
    staged_blobs_seen = set(index_items)
    for is_index in (True, False):
        # The staged blobs are judged by the staged allow-list; when the list is not in the
        # index yet (a new file), by the one `git add` would take from the work tree.
        entries = _allowed(index_all if is_index and allow_path in index_all else work, allow_path)
        allowed = {k: v[1] for k, v in entries.items()}
        items = index_items if is_index else [(rel, work[rel]) for rel in sorted(work)]
        for rel, data in items:
            if not is_index and (rel, data) in staged_blobs_seen:
                continue            # identical to a staged blob: scanned once, as the index view
            tag = M["staged"] if is_index and work.get(rel) != data else ""
            for f in check_content(rel, data, allowed, used):
                findings.append((rel, f[0], f[1], f[2] + tag))
            scanned += 1
    # An entry of the work-tree list that no finding candidate used is stale: the list is exactly
    # what is exempt now.
    for (_p, _k), (ln, _c) in sorted(work_entries.items(), key=lambda kv: kv[1][0]):
        if (_p, _k) not in used:
            findings.append((allow_path, ln, "stale-allow", M["stale"]))
    findings += [(".gitignore",) + f for f in check_ignore_contract(root)]
    return every, scanned, findings


def main(argv):
    ap = argparse.ArgumentParser(description="repository-wide no-bytes gate (CML-002)")
    ap.add_argument("--root", default=".")
    ap.add_argument("--rules-hash", action="store_true")
    ap.add_argument("--body-hash", action="store_true")
    ap.add_argument("--digest-of", action="store_true",
                    help="read hex digits or byte tokens on stdin and print the content half of an allow-list key")
    ap.add_argument("--list-rules", action="store_true")
    ap.add_argument("--suggest-allow", action="store_true",
                    help="after the findings, print file:line and the size of each finding an entry could exempt "
                         "(no entry text: a reviewer reads the source and writes the line)")
    args = ap.parse_args(argv)
    if args.rules_hash:
        print(rules_hash())
        return 0
    if args.body_hash:
        print(body_hash())
        return 0
    if args.digest_of:
        text = sys.stdin.read().strip()
        if re.fullmatch(r"(?:0[xX])?[0-9A-Fa-f]+", text):
            text = text[2:] if text[:2] in ("0x", "0X") else text
            print(digest_key(text))
        else:
            print(digest_key(_norm(_TOKEN.findall(text))))
        return 0
    if args.list_rules:
        print(json.dumps(RULES, sort_keys=True, indent=2))
        return 0
    try:
        files, scanned, findings = run(args.root)
    except GateError as exc:
        print("check-nobytes: error: %s" % exc, file=sys.stderr)
        return 2
    seen = set()
    for rel, line, kind, detail in sorted(findings):
        if (rel, line, kind, detail) in seen:
            continue
        seen.add((rel, line, kind, detail))
        print("FAIL %s%s: %s: %s" % (rel, ":%d" % line if line else "", kind, detail))
    if args.suggest_allow:
        for rel, line, kind, detail in sorted(seen):
            cut = [detail.find(t) for t in (M["fixture"], " that has no valid") if detail.find(t) >= 0]
            if cut:
                print("LISTABLE %s:%d  %s" % (rel, line, detail[:min(cut)]))
    sighash = sum(1 for f in files if f.lower().endswith(RULES["sighash"]["suffix"]))
    print("check-nobytes: %d files in the file set, %d scanned (%d %s), %d finding(s), rules %s"
          % (len(files), scanned, sighash, RULES["sighash"]["suffix"], len(seen), rules_hash()[:12]))
    return 1 if seen else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
