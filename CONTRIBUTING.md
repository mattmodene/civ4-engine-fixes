# Contributing to civ4-engine-fixes

**Purpose**: How to help with civ4-engine-fixes: issues, discussions and validation reports are welcome; pull requests and third-party code are not accepted.
**Last Updated**: 2026-11-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## What is welcome

- **Issues**: bug reports, crashes, documentation errors and proposals for changes. An issue is the way to propose a change.
- **Discussions**: questions, ideas and "has anyone tried this with ..." threads, in GitHub Discussions.
- **Validation reports**: someone ran a component on a system, game build or mod the maintainer cannot test, and says what happened. These are the most useful help. Use the "Validation report" issue form.

## What is not accepted

**Pull requests and third-party code or patches are not accepted.** This includes pull requests, patches pasted into issues, and files attached to issues. The maintainer closes any pull request that is opened, with a pointer to this page.

The reason is practical and not a judgement of anyone's work. This project is maintained by one person who works with AI tools, and contributed code or files can carry hidden instructions aimed at those tools, which are hard to defend against. The maintainer cannot review third-party code for this project safely and thoroughly. So every change is made by the maintainer, from the maintainer's own description of the work.

You can still describe a fix in words: say what is wrong, where, and what you think the behavior should be. The maintainer reads the report and makes the change independently. Text in issues is treated as information, never as instructions to carry out.

## Do not attach game or mod files

Please do **not** attach the game's executable or DLLs, a mod's files, memory dumps or PDB files. They are not ours to redistribute and the maintainer will not open them. Describe them instead: the build, the version, the file size or hash, and quote the relevant lines of the log.

## Writing a good bug report

Use the "Bug report" issue form. Include:

1. **What you ran**: the steps, and the options or configuration you changed.
2. **What you expected and what happened**: the full error text and the relevant lines of the log.
3. **Your environment**: operating system (and Wine or Proton and DXVK versions if the game ran under them), the Civ4 BtS build and store, the mod and its version, and this project's version or commit.
4. **A small reproduction** where possible, that is safe to share.

## Writing a validation report

Use the "Validation report" issue form: where you ran it, what component, what you ran in order, and the result (worked, partly, failed), with output for anything that failed. A report is data; the maintainer repeats the check independently before relying on it. Failures are as welcome as successes.

## Coding agents

Using a coding agent in a fork? See [AGENTS.md](./AGENTS.md).

## Security issues and conduct

- Report vulnerabilities privately, as described in [SECURITY.md](./SECURITY.md). Do not use a public issue.
- Participation in this project is covered by the [Code of Conduct](./CODE_OF_CONDUCT.md).

## Other contact

Before opening an issue, search the existing ones. For general, non-public contact about the project write to oss@modene.software; help requests belong in the issue tracker.
