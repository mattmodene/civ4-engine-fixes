#!/usr/bin/env python3
# tools/check-sidecars.py
#
# Purpose: the module-sidecar check and reader, a kit file of role `gate` (CML-005 item 8c). It is generalised from civ4-engine-fixes'
#          tools/check-sidecars.py, which was its source of behaviour and which the loader's sidecar corpus (SDK-004 item 10) confirmed
#          agrees with the loader's reference reader. A consumer's `make check-sidecars` (mk/sidecars.mk) runs it; this repository has no
#          module with a sidecar, so only the two tests run it here: tests/tools/test_check_sidecars.py (synthetic modules) and
#          tests/tools/test_sidecar_corpus.py (the corpus).
#          Arguments. --manifest names every module, by a `file`, a `sidecar` and a `config` line each (`sidecar SOURCE DEST`, the
#          stage manifest of the consumer); --describe-dir holds one `<name>.describe` file per module; --root is the tree the manifest's
#          paths are read in (default: the current directory); --stage checks a staged tree; --dest-dir is the stage folder the DLLs and
#          sidecars go to (default civ4ml/modules); --images-dir the folder of signature-image directories `exe-<label>` (default
#          signatures). A test stage's sidecar (`<module dir>/test/NAME.module.ini`) is checked the same way, with its module directory the
#          one above `test/` and its default section the module's own `NAME.ini`.
#          What it checks. For every `sidecar` line it fails (exit 1, one line per fault naming the module and the key) unless:
#            1. the sidecar is well formed in the SDK-004 form (items 2 to 7: the character sets, sections, every key's grammar, the
#               consistency rules of item 4) and is named for its module (`<name>.module.ini`, `file=<name>.dll`, the stem equal to the
#               descriptor `name`);
#            2. every descriptor field agrees with the descriptor the loader's own module host read back (tools/sidecar-describe.cpp,
#               one `<name>.describe` file per module): `name`, `version` byte for byte (and SemVer), `abi_required`, `target_kind`,
#               `effect`, `state`, `needs`, `mod_scope`, and for an adapter every identity (`guid`, `age`) in both directions;
#            3. `exe_builds` equals the build labels of the module's signature-image set (`mk/sigtable.mk`: the `sigtable-exe` set is
#               the `exe-*` directories) and is `any` for a module with no exe image set;
#            4. every key of the module's default section (`<name>.ini`, the config line of the same module directory) other than
#               `enabled` is a declared option with an equal `default`, every declared option that is not `hidden` appears in it, and
#               it sets neither `order` nor `multiplayer`;
#            5. `abi_required` is the lowest ABI that has every host function the module's sources call, directly or through a helper
#               (1.1 `mod_folder`, 1.3 the map watch, 1.4 `py_service_register`, 1.5 `field_offset`, 1.6 `field_info` and
#               `data_symbol`, 1.7 `data_claim` and `data_write`), and every needs word it asks for (1.2 `after-code-ready`); ABI_STEPS below is the table. A comment or
#               a string is not a call;
#            6. `capabilities` equals the ids the module announces, read from the text of its sources (every `capability_set` call in
#               the module's directory and the libraries it includes; not a run of the module).
#          With --stage DIR the staged copy of each sidecar must also exist, beside its DLL, byte-identical to its source.
#          `confirmed_builds` (format 2 only; SDK-004 item 4) is the advisory list of mod-DLL builds the producer
#          audited, `none` or ascending `<guid>-<age>` items, allowed only with `mod_scope=any` and a `target_kind` that holds the mod
#          DLL. It is not a descriptor field. The producer proves it equals the module's own table, in the producer's own way, by writing
#          that table as `<describe-dir>/<name>.confirmed_builds`, one `<guid>-<age>` per line (an empty file for a table with no
#          build), before this check runs: a sidecar with the key and no such file, a file for a sidecar without the key, and two
#          sets that differ each fail.
#          `requires` and `mods` are optional `[module]` keys (SDK-004 item 4; `bad-requires`, `bad-mods`): the modules this one needs
#          enabled, and the mods it applies to (`any`, or folders and `base`). Neither is a descriptor field, so neither is compared with
#          the DLL (SDK-004 item 9); civ4ml-manager evaluates them before Play.
#          The reader. `read_sidecar(text, stem)` implements SDK-004's value grammars (items 2, 4, 6 and 7: the list words `none` and
#          `any`, the ABI range, every option type's `default`, `min`/`max`, `values`, `max_len` and `summary`) and the verdict order
#          across sections; `file` must be `<stem>.dll` (`file-mismatch`); it accepts the loader's one key `arena_budget_bytes`, and lists
#          every fault it finds as `reason: line N: detail` (the line item 4 names for the reason; none for a fault about the whole
#          file). Inside one section the faults come in the order of SDK-004 item 4: the
#          faults of the lines first, in line order (a key the section has no word for, a present key's own grammar), then, when the section
#          ends, a key of another type (an option), a missing key (at the header's line), then `min` above `max`, then a bad `default`; in every section, [module] included. `arena_budget(text)` reads only that one key
#          for the kit's memory gate (tools/check-memory.py).
#          What it does not check: that the keys the module reads are exactly the declared options. That needs a run of the module's
#          code, and is the kit's option-reads check (tools/check-option-reads.py, CML-005 item 8d).
#          Usage: check-sidecars.py --manifest FILE --describe-dir DIR [--root DIR] [--stage DIR] [--dest-dir REL] [--images-dir REL]
#          Exit 0 ok, 1 a fault, 2 bad usage or an unreadable file.
# Authors: Matt Modene (@mattmodene)

import argparse
import os
import re
import sys

# SemVer 2.0.0 with PACK-001 item 15's numeric rules: three numeric parts of any length without a leading zero, a numeric
# pre-release identifier without a leading zero, build identifiers of any form; 1 or more bytes, no overall limit (HOST-007 item 9).
_PRE_ID = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                    r"(-" + _PRE_ID + r"(\." + _PRE_ID + r")*)?(\+[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?\Z")
ARENA_BUDGET_MAX = 4294967295   # SDK-004 item 4: arena_budget_bytes is 0 to 4294967295
AGE_MAX = 4294967295             # SDK-004 items 4 and 6: a CodeView age
DEST_DIR = "civ4ml/modules"      # where a module's DLL and sidecar are staged (--dest-dir)
IMAGES_DIR = "signatures"        # the signature-image directories `exe-<label>` (--images-dir)

MODULE_KEYS_REQUIRED = ("format", "name", "file", "version", "abi_required", "title", "source", "target_kind", "effect", "state",
                        "needs", "mod_scope", "exe_builds", "capabilities")
MODULE_KEYS_OPTIONAL = ("summary", "arena_budget_bytes", "default_order", "requires", "mods", "confirmed_builds")
NEEDS_ORDER = ("gamedll-mapped", "gamedll-ready", "pdb-map", "python-ready", "session-gate", "mod-adapter", "after-code-ready")
IDENTITY_KEYS = ("guid", "age", "mod")
OPTION_KEYS = {"type", "default", "title", "exposure", "min", "max", "values", "max_len", "summary"}
LOADER_KEYS = ("enabled", "order", "multiplayer")
# SDK-004 item 4 ("no limit stands on a guess"): a name in a format this project defines keeps its characters and loses
# its length, except where a ground is stated: a module `name` and a `file` stem are 1 to 251 bytes (`<stem>.dll` fits a 255-byte
# Windows name) and a mod folder 1 to 255 (one name component). The whole text, the title, the summary and the counts have no limit.
NAME_MAX = 255                                    # the longest name a Windows file system stores (the loader's kNameMaxBytes)
MODULE_NAME_MAX = NAME_MAX - len(".dll")          # 251: a module `name` and a `file` stem
NAME = re.compile(r"^[A-Za-z0-9._-]+$")
SOURCE = re.compile(r"^[A-Za-z0-9._-]+$")
PRINTABLE = re.compile(r"^[\x20-\x7e]+$")
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
DEC = re.compile(r"^(0|[1-9][0-9]*)$")
IID = re.compile(r"^[a-z0-9_]+$")
OPT_NAME = re.compile(r"^[a-z0-9._-]+$")
LABEL = re.compile(r"^[a-z0-9-]+$")
CAPABILITY = re.compile(r"^[a-z][a-z0-9-]*/[1-9][0-9]*$")   # SDK-003 item 7: a name of a-z 0-9 -, starting with a letter
ABI = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
INT32 = re.compile(r"^(0|-?[1-9][0-9]*)$")        # SDK-004 item 7: decimal, no leading zero, no `+`, and `-0` is refused
ENUM_VALUE = re.compile(r"^[a-z0-9._-]+$")


# The loader ABI steps (SDK-001 item 11.2), highest first: (the lowest ABI that has it, what a module does, the pattern that says it
# does it). The patterns read code only, comments and string literals removed. A pattern of None is the needs word `after-code-ready`.
# A helper counts as the host function it calls: `civml_field_bind_*` and `civml_data_bind*` of sdk/civml_field.h, and `mod_gate(` of
# the fix kit's lib/fixkit/mod_gate.h. The functions from 1.4 on are matched as members reached through `->` or `.`, so a module's own
# variable of the same name does not count. A new minor appends its lines here; the self-test compares them with the two headers.
ABI_STEPS = (
    ("1.7", "calls the host's data_claim", r"(?:->|\.)\s*data_claim\b"),
    ("1.7", "calls the host's data_write", r"(?:->|\.)\s*data_write\b"),
    ("1.6", "calls the host's field_info", r"(?:->|\.)\s*field_info\b|\bcivml_field_bind_\w+"),
    ("1.6", "calls the host's data_symbol", r"(?:->|\.)\s*data_symbol\b|\bcivml_data_bind\w*"),
    ("1.5", "calls the host's field_offset", r"(?:->|\.)\s*field_offset\b"),
    ("1.4", "calls the host's py_service_register", r"(?:->|\.)\s*py_service_register\b"),
    ("1.3", "calls the host's map watch", r"\bmap_watch\b|\bmap_state\b"),
    ("1.2", "needs after-code-ready", None),
    ("1.1", "calls the host's mod_folder", r"\bmod_gate\s*\(|\bmod_folder\b"),
)


def required_abi(code, needs):
    """(abi, why) of the lowest ABI that has everything a module uses: the first step of ABI_STEPS that its `code` or its `needs`
    words match, else 1.0."""
    for abi, why, pattern in ABI_STEPS:
        if ("after-code-ready" in needs) if pattern is None else re.search(pattern, code):
            return abi, why
    return "1.0", "does not call the host's mod_folder"


def _is_device_name(v):
    """A Windows device name, by the loader's own predicate (support/names.h `name_is_device`, the one the manager's `grammar::is_device_name`
    mirrors; HOST-007 item 6): the part before the first `.`, trailing spaces removed, is `CON`, `PRN`, `AUX`, `NUL`,
    `COM1` to `COM9` or `LPT1` to `LPT9`, in any case."""
    stem = v.split(".", 1)[0].rstrip(" ").upper()
    return stem in ("CON", "PRN", "AUX", "NUL") or (len(stem) == 4 and stem[:3] in ("COM", "LPT") and stem[3] in "123456789")


def _is_module_name(v):
    """The descriptor `name` grammar of SDK-001 item 11.4 (SDK-004 item 4): 1 to 251 of A-Z a-z 0-9 . _ -, not a device name."""
    return 1 <= len(v) <= MODULE_NAME_MAX and bool(NAME.match(v)) and not _is_device_name(v)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def _sections(text):
    """SDK-004 item 2's lexical layer, as far as this check needs it. Returns (list of (header, line, {key: (value, line)}),
    faults). Section order is kept (a repeated section is kept too: `read_sidecar` reports it, at its place); a repeated key with another value is reported, the first fault first."""
    faults = []
    bad = next((i for i, c in enumerate(text) if not (c in "\t\r\n" or 0x20 <= ord(c) <= 0x7E)), None)
    if bad is not None:
        return [], [_fault("bad-encoding", text.count("\n", 0, bad) + 1, "a byte outside printable ASCII, TAB, CR and LF")]
    out, cur = [], None
    for n, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]") and len(line) > 2:
            name = line[1:-1]
            cur = (name, n, {})
            out.append(cur)
            continue
        if "=" not in line:
            faults.append("syntax-error: line %d: not a section header, comment or key=value line" % n)
            continue
        if cur is None:
            faults.append("key-outside-section: line %d" % n)
            continue
        k, v = (s.strip() for s in line.split("=", 1))
        if k in cur[2] and cur[2][k][0] != v:
            faults.append("conflicting-key: line %d: %s repeated with another value" % (n, k))
        cur[2][k] = (v, cur[2][k][1] if k in cur[2] else n)    # a repeated key keeps its first line
    return out, faults


def _split_list(v, empty):
    """The members of a comma-separated list value. EMPTY is the one word that stands for the empty list in this key (SDK-004 item 4:
    `none` for `needs` and `capabilities`, `any` for `exe_builds`); the other word is then an ordinary member and fails the key's grammar."""
    return [] if v == empty else v.split(",")


def _within(v, limit):
    """Whether the decimal text `v` (already matched: digits, at most a leading `-`, no leading zero) is at most `limit` in magnitude. A
    longer text is over it without being converted: Python refuses int() of more than 4300 digits."""
    return len(v.lstrip("-")) <= len(str(limit)) and abs(int(v)) <= limit


def _abi(v):
    """(major, minor) of an `abi_required` value, each a decimal 0 to 65535 with no leading zero (SDK-004 item 4); None when it is not."""
    m = ABI.match(v)
    if not m or not _within(m.group(1), 65535) or not _within(m.group(2), 65535):
        return None
    return int(m.group(1)), int(m.group(2))


def _is_folder(v):
    """The `<Folder>` grammar of PACK-001 item 15 (the manager's `is_mod_folder`): 1 to 255 bytes of printable ASCII, the space
    included, except `< > : " / \\ | ? *` and `,` (the list separator); not starting with a space, not ending with a space or `.`; not a device name."""
    return (1 <= len(v) <= NAME_MAX and all(0x20 <= ord(c) <= 0x7E and c not in '<>:"/\\|?*,' for c in v)
            and not v.startswith(" ") and not v.endswith((" ", ".")) and not _is_device_name(v))


def _requires_ok(v):
    """SDK-004 item 4 `requires`: `none`, or module names (the `name` grammar, not `loader`) ascending in byte order, no duplicate (names compare without regard to case, so `A,a` is a duplicate; owner
    decision, 2026-12-08, "Base any case; A,a is a fault"), no count cap. `none` is the whole value and is no member of a list, in any letter case (SDK-004 item 4: the exact lower-case word alone keeps its meaning, so `None` is refused as a whole value too), as `any` is none of `mods`."""
    if v == "none":
        return True
    names = v.split(",")
    return (all(_is_module_name(n) and n.lower() not in ("loader", "none") for n in names) and all(a < b for a, b in zip(names, names[1:]))
            and len({n.lower() for n in names}) == len(names))


def _mods_ok(v):
    """SDK-004 item 4 `mods`: `any`, or folder names and the word `base` (in any letter case: folder names are case-insensitive, so `Base` and `BASE` are the word), ascending in byte order, no duplicate (folders compare without
    regard to case, so two spellings of one folder are a duplicate), no count cap. `any` is the whole list and is no member of one, in any letter case (owner decision, 2026-12-20, choice 3: `Any` is refused as a whole value too)."""
    if v == "any":
        return True
    names = v.split(",")
    if not all(n.lower() == "base" or (_is_folder(n) and n.lower() != "any") for n in names) or not all(a < b for a, b in zip(names, names[1:])):
        return False
    low = [n.lower() for n in names]
    return len(set(low)) == len(low)


def _confirmed_ok(v):
    """SDK-004 item 4 `confirmed_builds`: `none` as the whole value, or `<guid>-<age>` items (the GUID in item 6's 8-4-4-4-12 form, the age a
    decimal 0 to 4294967295 with no leading zero) ascending in byte order, no duplicate, no count cap."""
    if v == "none":
        return True
    items = v.split(",")
    return (all(len(i) > 37 and i[36] == "-" and GUID.match(i[:36]) and DEC.match(i[37:]) and _within(i[37:], AGE_MAX) for i in items)
            and all(a < b for a, b in zip(items, items[1:])))


def _int32(v):
    return int(v) if INT32.match(v) and _within(v, 2147483648) and int(v) <= 2147483647 else None


def _fault(reason, line, detail):
    """One fault, `reason: line N: detail`, or `reason: detail` for a fault about the whole file (line 0; SDK-004 item 4's "Line reported")."""
    return "%s: line %d: %s" % (reason, line, detail) if line else "%s: %s" % (reason, detail)


def _by_line(found):
    """The faults of FOUND, a list of (line, fault), in line order (a stable sort: two faults of one line keep the order they were found in)."""
    return [f for _, f in sorted(found, key=lambda lf: lf[0])]


def _module_faults(m, kl, hline, stem):
    """The faults of one [module] section, in SDK-004 item 4's order within a section (the faults
    of the whole section last): first the faults of the lines, in line order (a key this section does not have, then each present key's own
    grammar), then the faults that need the whole section: a missing key, reported at the header's line. M is the section's {key: value}, KL
    its {key: line}."""
    found = []

    def bad(reason, key, detail):
        found.append((kl[key], _fault(reason, kl[key], detail)))

    allowed = set(MODULE_KEYS_REQUIRED) | set(MODULE_KEYS_OPTIONAL)
    for k in m:
        if k not in allowed:
            bad("unknown-key", k, "[module] has no key %s" % k)
    if "format" in m and m["format"] not in ("1", "2"):
        bad("unsupported-format", "format", "format must be 1 or 2")
    if "name" in m and (not _is_module_name(m["name"]) or m["name"].lower() == "loader"):
        bad("bad-name", "name", repr(m["name"]))
    if "file" in m:
        fstem = m["file"][:-4]
        if not (m["file"].endswith(".dll") and 1 <= len(fstem) <= MODULE_NAME_MAX and NAME.match(fstem) and not _is_device_name(fstem)):
            bad("bad-file", "file", repr(m["file"]))
        elif fstem != stem:
            bad("file-mismatch", "file", "file is %r, the sidecar is named %s.module.ini, so it must be %s.dll (SDK-004 item 4)"
                % (m["file"], stem, stem))
    if "version" in m and not SEMVER.match(m["version"]):
        bad("bad-version", "version", "%r is not SemVer" % m["version"])
    if "abi_required" in m and _abi(m["abi_required"]) is None:
        bad("bad-abi", "abi_required", "%r (<major>.<minor>, each a decimal 0 to 65535 with no leading zero)" % m["abi_required"])
    for key in ("title", "summary"):
        if key in m and not PRINTABLE.match(m[key]):
            bad("bad-%s" % key, key, repr(m[key]))
    if "source" in m and not SOURCE.match(m["source"]):
        bad("bad-source", "source", repr(m["source"]))
    if "target_kind" in m and m["target_kind"] not in ("exe", "mod-dll", "both"):
        bad("bad-target-kind", "target_kind", repr(m["target_kind"]))
    if "effect" in m and m["effect"] not in ("presentation", "gamestate"):
        bad("bad-effect", "effect", repr(m["effect"]))
    if "state" in m and m["state"] not in ("none", "derived", "sidecar"):
        bad("bad-state", "state", repr(m["state"]))
    needs = _split_list(m.get("needs", "none"), "none")
    if "needs" in m and (any(n not in NEEDS_ORDER for n in needs) or needs != sorted(set(needs), key=NEEDS_ORDER.index)):
        bad("bad-needs", "needs", "%r (bit order, no duplicate, or none)" % m["needs"])
    if "mod_scope" in m and m["mod_scope"] not in ("any", "identities"):
        bad("bad-mod-scope", "mod_scope", repr(m["mod_scope"]))
    builds = _split_list(m.get("exe_builds", "any"), "any")
    # `any` stands for the whole list and `none` is not a word of this key: neither is taken as a build label inside a list, in any letter case
    # (SDK-004 item 4; the label grammar is lower case, so `Any` and `None`
    # fail it as well).
    if "exe_builds" in m and (any(not LABEL.match(b) or b in ("any", "none") for b in builds) or builds != sorted(set(builds))):
        bad("bad-exe-builds", "exe_builds", "%r (labels, ascending, no duplicate, or any)" % m["exe_builds"])
    caps = _split_list(m.get("capabilities", "none"), "none")
    if "capabilities" in m and (any(not CAPABILITY.match(c) for c in caps) or caps != sorted(set(caps))):
        bad("bad-capabilities", "capabilities", repr(m["capabilities"]))
    if "arena_budget_bytes" in m and not (DEC.match(m["arena_budget_bytes"]) and _within(m["arena_budget_bytes"], ARENA_BUDGET_MAX)):
        bad("bad-arena-budget", "arena_budget_bytes", "%r is not a decimal from 0 to 4294967295 with no leading zero" % m["arena_budget_bytes"])
    if "default_order" in m and not DEC.match(m["default_order"]):   # a decimal of any length, compared as a digit string (HOST-004 `order`)
        bad("bad-default-order", "default_order", repr(m["default_order"]))
    if "requires" in m and not _requires_ok(m["requires"]):
        bad("bad-requires", "requires", "%r (module names ascending in byte order, no duplicate, or none)" % m["requires"])
    if "mods" in m and not _mods_ok(m["mods"]):
        bad("bad-mods", "mods", "%r (folder names and base ascending in byte order, no duplicate, or any)" % m["mods"])
    if "confirmed_builds" in m and m.get("format") != "1" and not _confirmed_ok(m["confirmed_builds"]):
        bad("bad-confirmed-builds", "confirmed_builds", "%r (<guid>-<age> items ascending, no duplicate, or none)" % m["confirmed_builds"])
    section = []
    # A key of format 2 only: judged once the format is known, so it is the first fault of the section, after the lines' own.
    if "confirmed_builds" in m and m.get("format") == "1":
        section.append(_fault("unknown-key", kl["confirmed_builds"], "[module] has no key confirmed_builds in format 1"))
    return (_by_line(found) + section +
            [_fault("missing-key", hline, "[module] lacks %s" % k) for k in MODULE_KEYS_REQUIRED if k not in m])


def _identity_faults(header, i, kl, hline):
    """The faults of one [identity.*] section: its lines in line order (a foreign key, then each present key's grammar), then a missing key
    at the header's line (the order of `_module_faults`)."""
    found = []
    for k in i:
        if k not in IDENTITY_KEYS:
            found.append((kl[k], _fault("unknown-key", kl[k], "[%s] has no key %s" % (header, k))))
    if "guid" in i and not GUID.match(i["guid"]):
        found.append((kl["guid"], _fault("bad-guid", kl["guid"], "[%s] %r" % (header, i["guid"]))))
    if "age" in i and not (DEC.match(i["age"]) and _within(i["age"], AGE_MAX)):
        found.append((kl["age"], _fault("bad-age", kl["age"], "[%s] %r" % (header, i["age"]))))
    # An empty `mod=` (the key present, the value empty) names the unmodded game: the one key whose empty value is valid (SDK-004 item 6
    # and item 2's exception). A missing key is `missing-key`, below.
    if i.get("mod") and not _is_folder(i["mod"]):
        found.append((kl["mod"], _fault("bad-mod", kl["mod"], "[%s] %r" % (header, i["mod"]))))
    return _by_line(found) + [_fault("missing-key", hline, "[%s] lacks %s" % (header, k)) for k in IDENTITY_KEYS if k not in i]


def _option_faults(okey, o, kl, hline):
    """The faults of one [option.KEY] section of a valid header (SDK-004 item 7's value grammars), in the order of `_module_faults`:
    the faults of the lines in line order (the reserved key at the header, a key this section has no word for, each present key's own
    grammar: `type`, `title`, `exposure`, `summary`, `min`, `max`, `values`, `max_len`), then the faults that need the whole section, in the
    owner's order of 2026-12-20: a key of another type (the earliest first; it needs the `type`), a missing key (at the header's line), `min` above `max` (`bad-option-max`), a bad `default`. KL maps each
    key of the section to its line."""
    found = []
    tag = "[option.%s]" % okey
    t = o.get("type")

    def line(reason, key, detail):
        found.append((kl[key], _fault(reason, kl[key], "%s %s" % (tag, detail))))

    if okey in LOADER_KEYS:
        found.append((hline, _fault("reserved-option", hline, "%s is the loader's key" % okey)))
    for k in o:
        if k not in OPTION_KEYS:
            found.append((kl[k], _fault("unknown-key", kl[k], "[option.%s] has no key %s" % (okey, k))))
    if t is not None and t not in ("bool", "int", "enum", "text"):
        line("bad-option-type", "type", repr(t))
    if "title" in o and not PRINTABLE.match(o["title"]):
        line("bad-option-title", "title", "")
    if "exposure" in o and o["exposure"] not in ("user", "advanced", "hidden"):
        line("bad-option-exposure", "exposure", repr(o["exposure"]))
    if "summary" in o and not PRINTABLE.match(o["summary"]):
        line("bad-option-summary", "summary", "is not printable ASCII")
    valid = t in ("bool", "int", "enum", "text")
    belongs = {"int": ("min", "max"), "enum": ("values",), "text": ("max_len",), "bool": ()}.get(t, ())
    # The grammar of `min`, `max`, `values` and `max_len` is the key's own, whatever the option's type (even a missing one): it is judged as the
    # line is read, in line order, as the C++ reader does. What a key means for the type (the range of an int, the members of an enum, the
    # limit of a text) is used below only by the type that owns it.
    lo = _int32(o["min"]) if "min" in o else None
    hi = _int32(o["max"]) if "max" in o else None
    vals = o["values"].split(",") if "values" in o else None
    mx = (int(o["max_len"]) if DEC.match(o["max_len"]) and _within(o["max_len"], 4294967295) and o["max_len"] != "0" else None) if "max_len" in o else None
    broken = set()         # the keys whose own grammar failed: the other-type check below does not reach them
    if "min" in o and lo is None:
        line("bad-option-min", "min", "%r is not a decimal from -2147483648 to 2147483647 (no leading zero, no +, no -0)" % o["min"])
        broken.add("min")
    if "max" in o and hi is None:
        line("bad-option-max", "max", "%r is not a decimal from -2147483648 to 2147483647 (no leading zero, no +, no -0)" % o["max"])
        broken.add("max")
    if vals is not None and not (len(vals) >= 2 and all(ENUM_VALUE.match(x) for x in vals) and len(set(vals)) == len(vals)):
        line("bad-option-values", "values", "%r (2 or more unique values of 1 or more of a-z 0-9 . _ -, comma-separated)" % o["values"])
        vals = None
        broken.add("values")
    if "max_len" in o and mx is None:
        line("bad-option-max-len", "max_len", "%r is not a decimal from 1 to 4294967295" % o["max_len"])
        broken.add("max_len")
    # A key of another type needs the type, so it is judged when the section ends (after the lines, as the C++ reader does).
    foreign = [(kl[k], _fault("bad-option-key", kl[k], "%s %s does not belong to a %s option" % (tag, k, t)))
               for k in ("min", "max", "values", "max_len") if valid and k in o and k not in belongs and k not in broken]
    if t != "int":
        lo = hi = None
    if t != "enum":
        vals = None
    if t != "text":
        mx = None
    out = _by_line(found) + _by_line(foreign)
    if t is None:
        return out + [_fault("missing-key", hline, "%s lacks type" % tag)]
    if not valid:
        return out
    needed = ("default", "title", "exposure") + belongs
    out += [_fault("missing-key", hline, "%s lacks %s" % (tag, k)) for k in needed if k not in o]
    d = o.get("default")

    def section(reason, key, detail):
        out.append(_fault(reason, kl[key], "%s %s" % (tag, detail)))

    if t == "int" and lo is not None and hi is not None and lo > hi:
        section("bad-option-max", "max", "max %d is below min %d" % (hi, lo))
    if d is None:
        return out
    if t == "bool":
        if d not in ("true", "false"):
            section("bad-option-default", "default", "a bool is exactly true or false, not %r" % d)
    elif t == "int":
        val = _int32(d)
        if val is None:
            section("bad-option-default", "default", "%r is not an int in the decimal form" % d)
        elif (lo is not None and val < lo) or (hi is not None and val > hi):
            section("bad-option-default", "default", "%d is outside min and max" % val)
    elif t == "enum":
        if vals is not None and d not in vals:
            section("bad-option-default", "default", "%r is not one of values" % d)
    elif t == "text":
        # An empty default is valid (SDK-004 item 7's grammar, "0 to max_len", which allows an empty text default).
        if not ((d == "" or PRINTABLE.match(d)) and (mx is None or len(d) <= mx)):
            section("bad-option-default", "default", "%r is not 0 to max_len printable ASCII bytes" % d)
    return out


class _Into(object):
    """An `append` that files each fault under a section position (see `read_sidecar`)."""

    def __init__(self, sink, position):
        self.sink, self.position = sink, position

    def append(self, fault):
        self.sink.append((self.position, fault))


def _ordered(lexical, meaning):
    """The faults in SDK-004 item 4's verdict order: item 2's lexical faults (bad-encoding, line syntax) first, then the meaning from the top
    of the file down, a section's faults together and in the order they were found (the owner's order within a section, decided 2026-12-20: see the
    functions that build them),
    then the faults of the end of the file (`missing-section`, `bad-identity-count`, `inconsistent`)."""
    return list(lexical) + [f for _, f in sorted(meaning, key=lambda pf: pf[0])]


def _module_keys(secs):
    """The `{key: value}` of the last [module] section of SECS (`_sections`' result), `{}` when there is none: the section whose keys the
    model keeps when a header is repeated. `read_sidecar` takes its model's [module] from here and `arena_budget` its key, so the two
    cannot pick different headers."""
    keys = {}
    for header, _, k in secs:
        if header == "module":
            keys = {key: v for key, (v, _) in k.items()}
    return keys


def read_sidecar(text, stem):
    """Read a sidecar in SDK-004's form. STEM is the sidecar's own stem (`<stem>.module.ini`), which `file` must repeat as `<stem>.dll`.
    Returns (model, faults): model is {"module": {key: value}, "identities": {iid: {key: value}}, "options": {key: {key: value}}};
    every fault is `reason: line N: detail` (`reason: detail` for a fault about the whole file), the first being the verdict."""
    secs, lexical = _sections(text)
    faults = lexical
    model = {"module": _module_keys(secs), "identities": {}, "options": {}}
    if faults and faults[0].split(":")[0] == "bad-encoding":
        return model, faults
    lines = {}                       # section header -> (header line, {key: line})
    seen = set()                     # the headers met so far (a second one is `duplicate-section`)
    meaning = []                     # (position, fault): item 4's step 3 (the meaning from the top of the file down), stable within a position
    for at, (header, hline, keys) in enumerate(secs):
        faults = _Into(meaning, at)
        if header in seen:  # a repeated header is a fault of the meaning, at its own place in the file (item 4 step 3), not of the line syntax
            faults.append(_fault("duplicate-section", hline, "a second [%s]" % header))
        seen.add(header)
        flat = {k: v for k, (v, _) in keys.items()}
        kl = {k: n for k, (_, n) in keys.items()}
        lines[header] = (hline, kl)
        if header == "module":
            for f in _module_faults(flat, kl, hline, stem):
                faults.append(f)
        elif header.startswith("identity.") and IID.match(header[len("identity."):]):
            model["identities"][header[len("identity."):]] = flat
            for f in _identity_faults(header, flat, kl, hline):
                faults.append(f)
        elif header.startswith("option.") and not OPT_NAME.match(header[len("option."):]):
            faults.append(_fault("bad-option-name", hline, "[%s] (the key is 1 or more of a-z 0-9 . _ -)" % header))
        elif header.startswith("option."):
            okey = header[len("option."):]
            model["options"][okey] = flat
            for f in _option_faults(okey, flat, kl, hline):
                faults.append(f)
        else:
            faults.append(_fault("unknown-section", hline, "[%s]" % header))
    end = len(secs)                  # the end-of-file faults (step 4) sort after every section
    if not any(h == "module" for h, _, _ in secs):
        meaning.append((end, _fault("missing-section", 0, "no [module]")))
        return model, _ordered(lexical, meaning)
    m = model["module"]
    mline = lines["module"][1]
    needs = _split_list(m.get("needs", "none"), "none")
    nid = len(model["identities"])
    g = _Into(meaning, end).append   # step 4, at the end of the file: bad-identity-count, then the consistency rules
    if m.get("mod_scope") == "identities" and nid < 1:
        g(_fault("bad-identity-count", 0, "mod_scope=identities needs at least one identity section, there are %d" % nid))
    # The line of an `inconsistent` fault is the later of the lines of the two items in conflict (SDK-004 item 4):
    # an item is a key at its own line or an identity section at its header line, the first such section when there
    # are several.
    first_identity = min((lines["identity." + i][0] for i in model["identities"]), default=0)
    scope_ids = m.get("mod_scope") == "identities"

    def inconsistent(first, second, detail):
        g(_fault("inconsistent", max(first, second), detail))

    # The rules in the order of the reference reader (support/sidecar.cpp `check_consistency`; the corpus README lists it): each names the later
    # of the lines of its own two items, so the order decides the line a file that breaks several is refused at.
    adapter = "mod-adapter" in needs
    after = "after-code-ready" in needs
    if after and adapter:
        inconsistent(mline["needs"], 0, "needs holds after-code-ready, which excludes mod-adapter")
    if after and scope_ids:
        inconsistent(mline["needs"], mline["mod_scope"], "needs holds after-code-ready, which excludes mod_scope=identities")
    if after and nid:
        inconsistent(mline["needs"], first_identity, "needs holds after-code-ready, which excludes every [identity.*] section")
    if adapter and scope_ids:
        inconsistent(mline["needs"], mline["mod_scope"], "needs holds mod-adapter, which excludes mod_scope=identities")
    if adapter and nid:
        inconsistent(mline["needs"], first_identity, "needs holds mod-adapter, which excludes every [identity.*] section")
    if m.get("mod_scope") == "any" and nid:
        inconsistent(mline["mod_scope"], first_identity, "mod_scope=any with %d identity section(s)" % nid)
    if after and "abi_required" in m and (_abi(m["abi_required"]) or (0, 0)) < (1, 2):
        inconsistent(mline["needs"], mline["abi_required"],
                     "needs holds after-code-ready, which needs abi_required 1.2 or later (loader ABI 1.2 appended it)")
    if "confirmed_builds" in m and scope_ids:
        inconsistent(mline["confirmed_builds"], mline["mod_scope"], "confirmed_builds excludes mod_scope=identities")
    if "confirmed_builds" in m and m.get("target_kind") == "exe":
        inconsistent(mline["confirmed_builds"], mline["target_kind"], "confirmed_builds needs a target_kind with the mod DLL")
    # One `needs` word asks for a later minor (`after-code-ready`, 1.2, above); no capability list does. check_module adds the rules
    # that need the module's sources (ABI_STEPS), and the sidecar's value is held to the descriptor's.
    return model, _ordered(lexical, meaning)


def arena_budget(text):
    """The `arena_budget_bytes` of `[module]` in sidecar TEXT, for the kit's memory gate (tools/check-memory.py): (value, None), or
    (None, reason) when the key is malformed or the text is not lexically a sidecar (item 2: a byte outside printable ASCII, a line that
    is no section, comment or key, a key repeated with another value). Absent is 0. It reads the same lines and holds the same grammar
    as `read_sidecar` (SDK-004 item 4) and checks nothing else of the file."""
    secs, lexical = _sections(text)
    if lexical:
        return None, lexical[0]
    value = _module_keys(secs).get("arena_budget_bytes")    # a repeated [module] header: the last one's keys, as read_sidecar keeps them
    if value is None:
        return 0, None
    if not (DEC.match(value) and _within(value, ARENA_BUDGET_MAX)):
        return None, "arena_budget_bytes=%r is not a decimal digit string with no leading zero of 0 to %d" % (value, ARENA_BUDGET_MAX)
    return int(value), None


def parse_manifest(path):
    """The `sidecar SOURCE DEST`, `file SOURCE DEST` and `config SOURCE DEST` lines of tools/stage-manifest.txt."""
    out = {"sidecar": [], "file": [], "config": []}
    for n, raw in enumerate(read(path).decode("ascii").splitlines(), 1):
        parts = raw.split()
        if not parts or parts[0].startswith("#"):
            continue
        if len(parts) != 3 or parts[0] not in out:
            raise ValueError("%s line %d: expected `file|config|sidecar SOURCE DEST`" % (path, n))
        out[parts[0]].append((parts[1], parts[2]))
    return out


def image_set(module_dir, root):
    """The signature-image set the module links (its module.mk names `sigtable-<set>`), or None."""
    mk = os.path.join(root, module_dir, "module.mk")
    m = re.search(r"\bsigtable-([a-z0-9]+)\b", read(mk).decode("utf-8", "replace")) if os.path.exists(mk) else None
    return m.group(1) if m else None


def exe_labels(root):
    d = os.path.join(root, IMAGES_DIR)
    if not os.path.isdir(d):
        return []
    return sorted(n[len("exe-"):] for n in os.listdir(d) if n.startswith("exe-") and os.path.isdir(os.path.join(d, n)))


def parse_describe(text):
    desc, idents = {}, []
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            if k == "identity":
                idents.append(v)
            else:
                desc[k] = v
    return desc, idents


def announced_capabilities(module_dir, root):
    """The capability ids the module announces, read from its sources (CEF-004 item 5, "Capabilities"): every `capability_set(self,
    ID, ...)` call in the module's directory and in the libraries it includes (`module_text`), the ID a string literal or a constant
    initialised with one. Returns (sorted ids, faults). This reads the text of the sources, it does not run the module: a call it
    cannot resolve is a fault, never a skip."""
    text = module_text(module_dir, root)
    return _announced(text)


def module_text(module_dir, root, keep_strings=True):
    """The module's sources with comments removed (and, with `keep_strings=False`, string literals emptied: `strip_c`): every .cpp
    and .h under its directory and, for each `#include "lib/<name>/..."` in them or in a library file so taken, every .cpp and .h
    of lib/<name>/ (a header-only library calls the host from its header). An include in a comment takes nothing."""
    files = []
    mdir = os.path.join(root, module_dir)
    for top, dirs, names in os.walk(mdir):   # the module's whole tree: modules/<id>/core/ holds most of a module's code
        dirs.sort()
        files += [os.path.join(top, n) for n in sorted(names) if n.endswith((".cpp", ".h"))]
    for f in files:   # grows while it is walked, so a library's own includes are followed; each file is taken once
        for lib in re.findall(r'^[ \t]*#[ \t]*include[ \t]*"(lib/[A-Za-z0-9_-]+)/', strip_c(read(f).decode("utf-8", "replace")), re.M):
            ldir = os.path.join(root, lib)
            if os.path.isdir(ldir):
                files += [os.path.join(ldir, n) for n in sorted(os.listdir(ldir)) if n.endswith((".cpp", ".h")) and os.path.join(ldir, n) not in files]
    text = "\n".join(read(f).decode("utf-8", "replace") for f in files)
    return strip_c(text, keep_strings=keep_strings)


def _in_number(text, i):
    """Whether the `'` at `text[i]` stands inside a number (`10'000`, `0xFF'FF`): the word it ends starts with a digit."""
    k = i
    while k > 0 and (text[k - 1].isalnum() or text[k - 1] in "_.'"):
        k -= 1
    return text[k:i].lstrip(".")[:1].isdigit()


def strip_c(text, keep_strings=True):
    """C/C++ source with its comments removed, read the way the compiler reads it: a `//` or `/*` inside a string or character literal is
    not a comment, and a quote inside a comment opens nothing. `keep_strings=False` also empties the string literals (the quotes stay,
    the contents go, raw strings included), for a scan of code only. Lines ending in a backslash are joined first, as the compiler
    joins them; a block comment leaves a space and its newlines; a `'` inside a number is a digit separator, not a literal."""
    text = re.sub(r"\\\r?\n", "", text)
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if two == "//":   # a line comment runs to the newline
            while i < n and text[i] != "\n":
                i += 1
            continue
        if two == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(" " + "\n" * text.count("\n", i, j))
            i = j
            continue
        raw = re.match(r'(?:u8|u|U|L)?R"([^()\\ \t\n]{0,16})\(', text[i:i + 24]) if c in "RuUL" and not (out and (out[-1][-1:].isalnum() or out[-1][-1:] == "_")) else None
        if raw:
            end = text.find(")" + raw.group(1) + '"', i + raw.end())
            j = n if end < 0 else end + len(raw.group(1)) + 2
            lit = text[i:j]
            out.append(lit if keep_strings else '""' + "\n" * lit.count("\n"))
            i = j
            continue
        if c == "'" and _in_number(text, i):
            out.append(c)
            i += 1
            continue
        if c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            j = min(j + 1, n)
            out.append(text[i:j] if keep_strings else c + c)
            i = j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _announced(text):
    ids, faults = set(), []
    args = re.findall(r"capability_set\s*\(\s*[^,()]+,\s*([^,()]+?)\s*,", text)
    ncalls = len(re.findall(r"\bcapability_set\s*\(", text))
    if ncalls != len(args):   # a call this scan cannot read must not pass as "announces nothing"
        faults.append("%d capability_set call(s) in the sources, %d of a form this scan reads (capability_set(self, ID, ...))" % (ncalls, len(args)))
    for arg in args:
        if arg.startswith('"'):
            ids.add(arg.strip('"'))
            continue
        m = re.search(r'\b%s\s*=\s*"([^"]+)"' % re.escape(arg.split("::")[-1]), text)
        if m:
            ids.add(m.group(1))
        else:
            faults.append("cannot resolve the capability id %r passed to capability_set" % arg)
    return sorted(ids), faults


def module_dir_of(src):
    """The module's directory of a sidecar source: its own directory, or, for a test stage's sidecar (`modules/<id>/test/NAME.module.ini`,
    CEF-006 item 3), the module directory above `test/`, where its sources, `module.mk` and default section are."""
    d = os.path.dirname(src)
    return os.path.dirname(d) if os.path.basename(d) == "test" else d


def check_module(src, dest, cfg_src, describe_dir, root, stage):
    """Every fault of one module, each a line naming the module."""
    faults = []
    stem = os.path.basename(src)[:-len(".module.ini")] if src.endswith(".module.ini") else None
    if stem is None:
        return ["%s: a sidecar source is named <name>.module.ini" % src]
    tag = stem

    def f(msg):
        faults.append("%s: %s" % (tag, msg))

    module_dir = module_dir_of(src)
    try:
        text = read(os.path.join(root, src)).decode("ascii")
    except (OSError, UnicodeDecodeError) as e:
        return ["%s: cannot read %s: %s" % (tag, src, e)]
    model, sf = read_sidecar(text, stem)
    for s in sf:
        f("sidecar %s" % s)
    m = model["module"]
    if dest != "%s/%s.module.ini" % (DEST_DIR, stem):
        f("the sidecar is staged at %s, beside the DLL it is %s/%s.module.ini" % (dest, DEST_DIR, stem))
    if m.get("name") != stem:
        f("name is %r, the sidecar is named %s.module.ini (CEF-004 item 1: the stem is the descriptor name)" % (m.get("name"), stem))
    # The ABI a module requires is the lowest one that has everything it uses (ABI_STEPS; SDK-001 item 11.2), read from its sources
    # (the module's own and the library files it includes) and its sidecar's needs. Whatever its descriptor says, the sidecar's value
    # is held to this, and (below) to the descriptor's.
    text = module_text(module_dir, root)
    want_abi, why = required_abi(module_text(module_dir, root, keep_strings=False), _split_list(m.get("needs", "none"), "none"))
    if m.get("abi_required") != want_abi:
        f("abi_required is %r, the module %s, so it requires %s%s" % (
            m.get("abi_required"), why, want_abi, " (ABI %s appended it)" % want_abi if want_abi != "1.0" else ""))
    # `mods` (SDK-004 item 4): a module that stands down on a mod it does not suit lists exactly the mods it supports in its source
    # (`constexpr const char* kMods[] = {...}`, the list its mod_gate call takes), and a sidecar that restricts `mods` has that call.
    mods_decl = re.search(r"\bkMods\s*\[\s*\]\s*=\s*\{([^}]*)\}", text)
    side_mods = m.get("mods")
    restricted = side_mods is not None and side_mods != "any"
    if mods_decl and re.search(r"\bmod_gate\s*\(", text):
        src_mods = sorted(x.lower() for x in re.findall(r'"([^"]*)"', mods_decl.group(1)))
        if not restricted:
            f("the module stands down on a mod it does not suit (mod_gate, kMods) and the sidecar's mods is %r, not a list" % side_mods)
        elif sorted(x.lower() for x in side_mods.split(",")) != src_mods:
            f("mods is %r in the sidecar, the module's kMods lists %r" % (side_mods, ",".join(src_mods)))
    elif restricted:
        f("mods is %r in the sidecar and the module has no mod_gate over a kMods list: it would apply on a mod it does not support" % side_mods)
    # the descriptor, as the loader's host read it back
    dpath = os.path.join(describe_dir, stem + ".describe")
    try:
        desc, idents = parse_describe(read(dpath).decode("ascii"))
    except (OSError, UnicodeDecodeError) as e:
        f("no descriptor to compare with (%s): %s" % (dpath, e))
        desc, idents = None, []
    if desc is not None:
        for key in ("name", "version", "abi_required", "target_kind", "effect", "state", "needs", "mod_scope"):
            if m.get(key) != desc.get(key):
                f("%s is %r in the sidecar, the descriptor says %r" % (key, m.get(key), desc.get(key)))
        side_ids = sorted("%s:%s" % (i.get("guid"), i.get("age")) for i in model["identities"].values())
        for ident in sorted(set(idents) - set(side_ids)):
            f("the descriptor's identity %s has no [identity.*] section in the sidecar" % ident)
        for ident in sorted(set(side_ids) - set(idents)):
            f("the sidecar's identity %s is not in the descriptor's identity set" % ident)
        if len(side_ids) != len(set(side_ids)):
            f("two [identity.*] sections name one identity")
    # the confirmed builds, against the producer's own table (SDK-004 item 9's duty for `capabilities`, applied to this list)
    proof = os.path.join(describe_dir, stem + ".confirmed_builds")
    listed = m.get("confirmed_builds")
    if os.path.exists(proof):
        try:
            table = set(read(proof).decode("ascii").split())
        except (OSError, UnicodeDecodeError) as e:
            f("cannot read the module's table of confirmed builds %s: %s" % (proof, e))
            table = None
        if listed is None:
            f("%s holds the module's confirmed builds and the sidecar has no confirmed_builds" % proof)
        elif table is not None and set([] if listed == "none" else listed.split(",")) != table:
            f("confirmed_builds is %r in the sidecar, the module's table (%s) lists %r" % (listed, proof, ",".join(sorted(table)) or "none"))
    elif listed is not None:
        f("confirmed_builds is %r and there is no %s to prove it equals the module's own table" % (listed, proof))
    # the capabilities the module announces
    ids, cfaults = announced_capabilities(module_dir, root)
    for c in cfaults:
        f(c)
    announced = ",".join(ids) if ids else "none"
    if not cfaults and m.get("capabilities") != announced:
        f("capabilities is %r in the sidecar, the module announces %r (capability_set in its sources)" % (m.get("capabilities"), announced))
    # the signature-image set
    imgset = image_set(module_dir, root)
    want = ",".join(exe_labels(root)) if imgset == "exe" else "any"
    if m.get("exe_builds") != want:
        f("exe_builds is %r, the module's signature-image set (%s) gives %r" % (m.get("exe_builds"), imgset or "none", want))
    # the default section
    try:
        cfg_text = read(os.path.join(root, cfg_src)).decode("ascii")
    except (OSError, UnicodeDecodeError) as e:
        f("cannot read the default configuration %s: %s" % (cfg_src, e))
        cfg_text = None
    if cfg_text is not None:
        secs, _ = _sections(cfg_text)
        section = {k: v for h, _, keys in secs if h == stem for k, (v, _) in keys.items()}
        if not any(h == stem for h, _, _ in secs):
            f("%s has no [%s] section" % (cfg_src, stem))
        for k, v in section.items():
            if k == "enabled":
                continue
            if k in ("order", "multiplayer"):
                f("the default section sets %s, the loader's key (CEF-004 item 6)" % k)
            elif k not in model["options"]:
                f("the default section's key %s is not a declared option" % k)
            elif model["options"][k].get("default") != v:
                f("option %s: default is %r in the sidecar, %r in the default section" % (k, model["options"][k].get("default"), v))
        for k, o in model["options"].items():
            if o.get("exposure") != "hidden" and k not in section:
                f("option %s (exposure %s) does not appear in the default section" % (k, o.get("exposure")))
    # the staged copy
    if stage is not None:
        staged = os.path.join(stage, dest)
        if not os.path.isfile(staged):
            f("the stage lacks %s" % dest)
        elif read(staged) != read(os.path.join(root, src)):
            f("the staged %s differs from its source %s" % (dest, src))
        if not os.path.isfile(os.path.join(stage, "%s/%s.dll" % (DEST_DIR, stem))):
            f("the stage has a sidecar and no DLL %s/%s.dll" % (DEST_DIR, stem))
    return faults


def main(argv):
    global DEST_DIR, IMAGES_DIR
    ap = argparse.ArgumentParser(prog="check-sidecars.py", add_help=False)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--describe-dir", required=True)
    ap.add_argument("--root", default=".")      # the tree the manifest's paths are read in (a vendored copy of this file is not at it)
    ap.add_argument("--stage")
    ap.add_argument("--dest-dir", default=DEST_DIR)
    ap.add_argument("--images-dir", default=IMAGES_DIR)
    try:
        a = ap.parse_args(argv)
        man = parse_manifest(a.manifest)
    except (SystemExit, ValueError, OSError) as e:
        print("check-sidecars: %s" % (e if not isinstance(e, SystemExit) else "bad usage"), file=sys.stderr)
        return 2
    DEST_DIR, IMAGES_DIR = a.dest_dir.strip("/"), a.images_dir.strip("/")
    faults = []
    dll_stems = sorted(os.path.basename(d)[:-4] for _, d in man["file"] if d.startswith(DEST_DIR + "/") and d.endswith(".dll"))
    side_stems = sorted(os.path.basename(s)[:-len(".module.ini")] for s, _ in man["sidecar"] if s.endswith(".module.ini"))
    for stem in sorted(set(dll_stems) - set(side_stems)):
        faults.append("%s: the manifest stages %s/%s.dll and no `sidecar` line for it (CEF-004 item 3)" % (stem, DEST_DIR, stem))
    for stem in sorted(set(side_stems) - set(dll_stems)):
        faults.append("%s: a `sidecar` line whose stem is not a staged DLL's (CEF-004 item 3)" % stem)
    if len(side_stems) != len(set(side_stems)):
        faults.append("the manifest names one sidecar twice")
    for src, dest in man["sidecar"]:
        stem = os.path.basename(src)[:-len(".module.ini")]
        cfg = [c for c, _ in man["config"] if os.path.dirname(c) == module_dir_of(src) and os.path.basename(c) == stem + ".ini"]
        if len(cfg) != 1:
            faults.append("%s: the manifest has no config line for its default section (%s.ini beside the sidecar)" % (stem, stem))
            continue
        faults += check_module(src, dest, cfg[0], a.describe_dir, a.root, a.stage)
    if faults:
        for line in faults:
            print("check-sidecars: " + line)
        return 1
    print("check-sidecars: %d sidecar(s) agree with the descriptors the loader's module host read back, the signature-image sets and "
          "the default sections%s" % (len(man["sidecar"]), "; the staged copies match" if a.stage else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
