# tests/fixtures/sidecar-corpus Index

**Purpose**: The module-sidecar conformance corpus of SDK-004: sidecars with their expected verdicts, as data that a consumer vendors byte for byte and pins by hash. Read `README.md` first. Lists direct children only.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

This file is part of the corpus: the hash in `PIN.txt` covers it, so a change here means a new pin and a new copy in every consumer.

## Files in This Directory

- **[README.md](./README.md)** - What the corpus is, the form of an `.expect` file, how a runner runs the cases, and what they cover
- **[CASES.md](./CASES.md)** - Generated table of the cases: verdict, reason word, line, and what each shows
- **[PIN.txt](./PIN.txt)** - The file count and the one SHA-256 over every other file of the corpus
- **[LICENSE](./LICENSE)** - The MIT licence that stays with the data

## Subdirectories

### [cases/](./cases/)
One `NAME.module.ini` per case with its `NAME.expect`, written by the loader's `tools/gen-sidecar-corpus.py`. It holds no documentation, so it has no index of its own; `CASES.md` lists the cases.
