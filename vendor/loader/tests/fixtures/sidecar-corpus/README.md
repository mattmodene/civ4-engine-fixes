# Module-sidecar conformance corpus

**Purpose**: One set of module sidecars (`<case>.module.ini`) with their expected verdicts and records (`<case>.expect`), stating the format of SDK-004 (items 2 to 7) as data. This loader repository's reference reader (`support/sidecar.{h,cpp}`) is held to it by `tests/native/test_sidecarcorpus.cpp`; a consumer (civ4ml-manager, civ4-engine-fixes' `check-sidecars`) vendors the corpus, pins it by hash and tests its own reader against it. The consumer's reader is its own re-implementation: it never links the reference reader (SDK-004 item 10).
**Last Updated**: 2026-12-29
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## What is here

| Path | What |
|---|---|
| `cases/NAME.module.ini` | One sidecar per case. The file name without `.module.ini` is the sidecar's own `<stem>`, which `file` must repeat (`<stem>.dll`). |
| `cases/NAME.expect` | The expected verdict for that file (below). |
| `CASES.md` | A generated human index: case, verdict, reason, line, and what it shows. No runner reads it. |
| `PIN.txt` | The one SHA-256 over the whole corpus, and the file count. A consumer checks its copy against it. |
| `LICENSE` | MIT, the loader's. It stays with the data. |
| `INDEX.md` | The folder's index. No runner reads it; the pin covers it like every other file. |

Everything but `INDEX.md`, `README.md` and `LICENSE` is written by `tools/gen-sidecar-corpus.py` (standard library only; `--check` verifies the tree and the pin and writes nothing). **Do not hand-edit a case**: edit the generator, run it, and re-pin in every consumer in one change. The expected verdicts are written in the generator by hand from SDK-004, never taken from the reference reader's output; the reader is checked against them, not the other way round.

**The fixtures are byte-exact.** Some hold CR on purpose (the CRLF cases) and one holds a byte-order mark; no line-ending conversion may touch them. This repository's `.gitattributes` marks `tests/fixtures/sidecar-corpus/**` `-text`; a consumer that copies the folder must keep the bytes.

**No byte of a game or a mod is here.** Every file is synthetic text: GUIDs are made-up, version and folder names are invented. The corpus holds only committed UTF-8 text: a file that is not text (a NUL byte, UTF-16) cannot be committed (CML-002's no-bytes gate), so the NUL, control-byte and UTF-16 refusals are proved by the reference reader's own test (`tests/native/test_sidecar.cpp`, `test_lexini.cpp`); a consumer tests them in its own suite. The corpus carries the byte-order-mark and non-ASCII (UTF-8) cases, which are text.

## `<case>.expect`

Lines of `key=value` (LF line ends; the value is the rest of the line, with no escape; every value is printable ASCII). The first line is `verdict=`.

**A refusal** has three lines, in this order:

```
verdict=reject
reason=<the reason word>
line=<N>
```

`reason` is the first fault by SDK-004 item 4's verdict order; `line` is the 1-based line it names, or `0` for a fault about the whole file (`missing-section`, `bad-identity-count`). Every case that is a refusal holds exactly one fault, except the `order-*` cases, which state which of several is first, and the `*-beats-*` cases of the lexical layer.

**An accepted file** has `verdict=ok` and then its parsed records, one `key=value` line each, as the file writes them (blanks around a name or a value trimmed; a repeated key once), in this order and no other:

1. `module.<key>=<value>` for each `[module]` key the file has, in the order of item 4's table: `format`, `name`, `file`, `version`, `abi_required`, `title`, `source`, `target_kind`, `effect`, `state`, `needs`, `mod_scope`, `exe_builds`, `capabilities`, then the optional `summary`, `arena_budget_bytes`, `default_order`, `requires`, `mods`, `confirmed_builds`. An absent optional key has no line (so `requires=none` and no `requires` are different), and a list is the text as written (`needs=gamedll-ready,python-ready`).
2. For the N-th `[identity.<iid>]` in file order (N from 1): `identity.N.id`, `identity.N.guid`, `identity.N.age`, `identity.N.mod` (the value is empty for an empty `mod=`).
3. For the N-th `[option.<key>]` in file order: `option.N.key`, then each key the section has, in this order: `type`, `default`, `title`, `exposure`, `min`, `max`, `values`, `max_len`, `summary`. A text option with an empty default has the line `option.N.default=` with nothing after the `=`.

A consumer compares the text it makes from its parsed records, as these lines, with the `.expect` file byte for byte. What a consumer's own record looks like is its business; the lines are the shared form.

## How a runner runs them

For every `cases/NAME.module.ini`:

1. Read the file's bytes whole (no limit: the whole file is the input) and run the reader with the stem `NAME`.
2. Compare the verdict, the reason and the line (or, for an accepted file, the records) with `cases/NAME.expect`.
3. Report the denominator (cases run, accepted, rejected), not only a pass: a runner that matched fewer cases than the corpus holds is a failure. Also require that every reason word below has a case and that no `.expect` names a word outside the list, so a rule cannot lose its fixture unnoticed.
4. A `.module.ini` with no `.expect`, or the reverse, is a failure.

The reason words (SDK-004 item 4's table and items 3, 6 and 7): `bad-encoding`, `syntax-error`, `key-outside-section`, `conflicting-key`, `unknown-section`, `duplicate-section`, `missing-section`, `unknown-key`, `missing-key`, `unsupported-format`, `bad-name`, `bad-file`, `bad-version`, `bad-abi`, `bad-title`, `bad-source`, `bad-target-kind`, `bad-effect`, `bad-state`, `bad-needs`, `bad-mod-scope`, `bad-exe-builds`, `bad-capabilities`, `bad-summary`, `bad-arena-budget`, `bad-default-order`, `bad-requires`, `bad-mods`, `bad-confirmed-builds`, `file-mismatch`, `bad-guid`, `bad-age`, `bad-mod`, `bad-identity-count`, `inconsistent`, `bad-option-name`, `reserved-option`, `bad-option-type`, `bad-option-default`, `bad-option-title`, `bad-option-exposure`, `bad-option-min`, `bad-option-max`, `bad-option-values`, `bad-option-max-len`, `bad-option-summary`, `bad-option-key`.

## What the corpus covers

- **One case at least for every reason word**, and a case for each grammar edge SDK-004 item 4 names: `default_order` at 0, 65535, one more and a 30-digit value; the list words of `requires` and `mods` (`none`, `any`, `base` in any case, two spellings of one name, a name inside a list); an empty `mod=` on an identity; an empty text default; input above the old 16384 bytes (accepted, 24 KiB of comments); CRLF; a byte-order mark refused.
- **`confirmed_builds`**: format 2 is format 1 plus this one optional key. Accepted: a format-2 file without it, `none`, one item, several in byte order (not number order), age 0 and 4294967295, `target_kind=both`. `bad-confirmed-builds`: every form outside the grammar (empty, `None`, `none` inside a list, order, duplicate, an empty item, a space, upper case, a short or undashed GUID, a missing, empty, leading-zero, too large or non-decimal age). In a format-1 file the key is `unknown-key` whatever its value (a value outside the grammar is not judged), wherever `format` stands and before a missing key; without `format` the fault is `missing-key`. Beside `mod_scope=identities`, or a `target_kind` without the mod DLL, it is `inconsistent` at the later key. Every GUID in these cases is synthetic.
- **No former limit**: each former limit plus one is accepted (an `<iid>` of 33 bytes, 17 identities, an `exe_builds` label of 33 bytes, nine capabilities, 33 options, an option key of 65 bytes, an enum of 17 values, `max_len` of 513 and the largest, a title and a summary of 300 bytes, a `name` of 251 and a refusal at 252); a malformed `arena_budget_bytes` (empty, leading zero, sign, letters, hex, one over 4294967295, twenty digits) and the valid 0, a number and the maximum; a Windows device name refused in `name`, `file` and `requires` and accepted when it only looks like one (`console`, `com10`); the widened `<Folder>` (a space inside a name, 255 bytes accepted and 256 refused, a forbidden character, a trailing dot, a device name).
- **The consistency rules and the verdict order** of item 4.

## Rules the reference reader fixes where the record is open

SDK-004 item 4 leaves a few choices to the build, and records what the owner decided about them on 2026-12-20. Every choice below is decided, and the corpus follows each except the order of the line-syntax faults, which is decided in principle and not yet built: the corpus holds no case that pins it. If the owner decides otherwise, the corpus and `tests/native/test_sidecar.cpp` change together and consumers re-pin.

- **The order of faults within one section (decided 2026-12-20).** A fault in a key that is present (its own grammar: `bad-name`, `bad-option-min` and the like) is judged as that line is read, in line order, whatever the section and whatever the option's type. The faults that need the whole section follow, when the section ends, in this order: a key of another type in an `[option.<key>]` section (`bad-option-key`, the earliest by line), a missing key (`missing-key`, the section header's line), `min` above `max` (`bad-option-max`), then the default (`bad-option-default`). The same order applies in every section, `[module]` included. Item 4's order across sections is unchanged.
- **`inconsistent` line (decided 2026-12-20).** The line of the later of the two items in conflict. An item is a key at its own line or an `[identity.*]` section at its header line; where several identity sections take part, the item is the first such section.
- **The order of the `inconsistent` rules** (not part of the owner's decision; as implemented) when a file breaks several: `after-code-ready` with `mod-adapter`, with `mod_scope=identities`, with an identity section, then `mod-adapter` with `mod_scope=identities`, with an identity section, then `mod_scope=any` with an identity section, then `abi_required` below 1.2 with `after-code-ready`. The corpus holds one fault per case, so only the rule itself is tested.
- **The reserved words of a list (decided 2026-12-20).** A reserved word is refused whatever its letter case, in each key that reserves it: `none` in a `requires` list, `any` in a `mods` list and in an `exe_builds` list, and both words in a `capabilities` list (neither is a capability name). A whole value in another case (`requires=None`, `mods=Any`, `exe_builds=Any`) is refused with the same reason as the lower-case misuse; only the exact lower-case whole-value forms keep their meaning (`requires=none`, `mods=any`, `exe_builds=any`, `capabilities=none`). A word that a key does not reserve stays a name: `a,any` in `requires` and `a,none` in `mods` pass, read as a module name and a folder name.
- **`none` inside `exe_builds` (decided 2026-12-20).** `none` is refused in `exe_builds` in any letter case, whole (`exe_builds=none`) or in a list (`a,none`): it is no word of the key, and no build label is named for it.
- **The order of `conflicting-key` and `key-outside-section` against the meaning faults (decided in principle 2026-12-20; not yet built).** These two line-syntax faults are judged where they stand in the file, in line order with the meaning faults, as the reference reader does today (`support/sidecar.cpp` stops at the first fault in file position). The kit reader still reports them first, with the other lexical faults, wherever they stand; it follows once the decision is built in the reference reader. The corpus pins neither answer yet.
- **`file`'s `<stem>`** (as implemented) is compared byte for byte with the sidecar's own stem, which is the case name here.
