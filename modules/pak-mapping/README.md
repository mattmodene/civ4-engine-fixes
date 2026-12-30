# pak-mapping

**Purpose**: Make the ini key `DisablePAKMemoryMapping` take effect ([FIX-004](../../docs/architecture/adrs/fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md), [design](../../docs/pak-mapping-fix-design.md)).
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

With `DisablePAKMemoryMapping = 1` under `[CONFIG]` in `CivilizationIV.ini` the game is meant to read its art archives instead of mapping them into its 32-bit address space, but it looks the key up only after the start-up archives are mapped. The module points the call that leads to the first archive open at a stub, which reads the key with the engine's own lookups on the ini object the game has loaded, decides, and jumps to the original target.

The ini key is the switch and the module has no option. With the key 0 or absent the game behaves as without the module.

It runs on the Steam and GOG builds. On any other build, or when a window does not verify, it registers no patch and says why.

Run in game on Steam on 2026-12-28 with the key at 1 and at 0, beside the minimap and latitude modules ([FIX-004](../../docs/architecture/adrs/fix/FIX-004-pak-mapping-key-honoured-at-the-catalog-call.md) obligations). On GOG it ran on 2026-12-29 with the key at 1 (a new game) and at 0 (to the main menu); no turn was ended and no save loaded there.

## Writes to game data

Both go through the loader's `data_write`; the module stores to neither itself.

| Word | When | Claim |
|---|---|---|
| The one-byte mapping flag, static data of the exe | Set from 1 to 0, only when the key's value is nonzero and the current group is as it was | `data_claim` in `module_init`; a refused claim leaves no patch |
| The ini object's current group, in a heap object | Put back after the lookups, when they changed it | None: the loader checks the write and cannot claim a heap address |

Before any lookup the module writes the current group's own value back to it. If the loader refuses that, the module looks nothing up and writes nothing. If it refuses the later restore, the flag is left alone. Nothing is undone at shutdown.

## Log lines

| Line | Meaning |
|---|---|
| `armed: windows verified, patch registered` | `module_init` claimed the flag byte and registered the call-site patch |
| `not armed: reason=<word>` | Nothing is patched: `unknown-build`, `window-missing`, `window-failed`, `flag-mismatch`, `claim-refused` (with `status=`), `patch-refused` (with `status=`) |
| `the loader's HostApi has no data_claim and data_write (ABI 1.7); not starting` | The module does not start |
| `catalog-call: byte-before=<n> byte-after=<n> section=<..> key=<..> value=<n> wrote=<0\|nothing> reason=<word> group=<word>` | The stub ran. Reasons: `ini-disables`, `ini-keeps-mapping`, `section-absent`, `key-absent`, and at WARN `no-object`, `unexpected-byte`, `group-refused`, `write-refused`. Group: `restored`, `unchanged`, `unread`, `probe-refused`, `refused`. A refused write adds `status=` |
| `not-reached: the patched call had not run by python-ready` | The module armed and then did not act |

The loader logs the claim; `armed` is logged at registration, so also check that no `disabled` line names the module.

Build and test: `make build`, `make test-native`, `make selftest-pak-mapping`, `make test-loader-hosted`, `make test-pak-mapping-wine`, `make stage-play`.
