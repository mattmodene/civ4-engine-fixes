# Latitude in the Stock Beyond the Sword Game DLL (Spike L4)

**Purpose**: Spike L4 of FIX-002: where the unmodded Beyond the Sword `CvGameCoreDLL.dll` (GOG and Steam builds) computes latitude, whether any caller carries an inlined copy, the formula kind a stock adapter must reproduce, and the hashed signatures that locate the function without a PDB (ladder rank 6).
**Last Updated**: 2026-12-15
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Permission and method

This rests on the maintainer's Civilization IV permission of 2026-11-28, which covers the game's closed binaries. The permission's purpose is never commercial and never to remove the need to own a legitimate copy of the game (entry `civ4`). The read was static, on local copies of both files kept outside every repository. No process was attached to, and no code is reproduced here: instruction shapes are described in words, and the windows are published only hashed.

Evidence labels: `[binary: <build>]` is read from the DLL's code; `[source: published Firaxis SDK]` is the game-core source Firaxis published, read here from a copy that ships with a Firaxis scenario of the Steam install, to orient only; `[inferred]` is reasoned from the rest. Nothing here is `[documented]`. **No PDB ships with the stock DLL**, so every function name below is an identification from the code's shape and its callers, labelled as such.

## The builds read

| | GOG | Steam |
|---|---|---|
| PE `TimeDateStamp` | 0x4A0C246C | 0x53674F83 |
| File size | 4,949,304 bytes | 4,943,872 bytes |
| File SHA-256 | 7f9f23905177396972f87a168ec785f006be1d5b9ff730484b05c565a9396278 | 9837629e59f23bfcb634fdf3908af0838fa53cd2595b0da99ef3a668efc96269 |
| Protection | none: plain sections, no `.bind` section; an Authenticode signature is appended | none: plain sections, no `.bind` section, no signature |
| CodeView GUID, age (no PDB ships) | 8263F97A-31C1-4907-BA88-7DF71FCA058B, 1 | B13880FE-CB0D-40D9-B9A2-647A1E077283, 1 |

The SHA-256 values are digests of the whole files, given to identify the builds; they are not file content.

**The two `.text` sections are byte-identical** [binary: both builds, a byte comparison of the section]. The files differ only in the header, `.rdata`, `.reloc` and the GOG signature. Their CodeView records carry different GUIDs [binary: both builds, the debug directory], so a stock adapter's identity set names two builds even though one window serves both. Every address below is therefore the same in both builds, and so is every window.

## The latitude function

**One function computes latitude: the plot's latitude getter, at RVA 0x0017EAC0, 125 bytes** [binary: both builds]. It is found through its Python registration: the wrapper that the `getLatitude` name is registered with tail-jumps to it. It is not exported.

**Formula kind: integer percent degrees** [binary: both builds], as follows:

1. It reads the map through the global map pointer, and reads the wrap flags, grid width and grid height as plain fields of the map, with no call.
2. On a map that wraps in Y and not in X, it takes the plot's column times one hundred, divided by the grid width. Otherwise it takes the plot's row times one hundred, divided by the grid height. The divisor is the full width or height, never one less. **The grid height here is in plots**, the same unit as the plot's row (a cell is four plots, so a grid of 24 x 34 cells has a height of 136) [inferred: the function divides the plot's row field by the map's grid height field with no scaling between them, so both are in one unit, and the plot's row runs over plot rows; the in-game answer of the map's grid height has not been checked against a map of known cell size, and the in-game parity session does that with the test-only latitude-rows map (96 x 136 plots)].
3. It multiplies that whole percentage by the top latitude minus the bottom latitude, and divides by one hundred. The top and bottom latitude come from two out-of-line getters.
4. It adds the bottom latitude and returns the absolute value.

Every division truncates toward zero, so the result is whole degrees, with two truncations.

[source: published Firaxis SDK] agrees line for line. This replaces the draft's `[inferred]` stock formula.

**How this differs from the C2C kind** (see [the C2C read](./latitude-coverage-c2c.md)):

- **Units and truncation.** C2C interpolates in signed minutes with one division. Stock interpolates in whole degrees through an intermediate percentage with two divisions. Stock therefore has at most 100 distinct percentages (0 to 99) between the poles, whatever the map's height.
- **Divisor.** Stock divides by the full height, so its top row never reaches the top latitude. C2C divides by the height less one on a map that does not wrap in Y.
- **Sign.** Stock has no signed variant: it returns only the absolute value.
- **Wrap test.** Both use the column on a map that wraps only in Y.

An adapter's band mapping must reproduce this formula over the narrower band, and the core needs a separate "percent degrees" formula kind (FIX-002, the shared core).

**The top and bottom getters are identical-code-folded** [binary: both builds]. Each is a single field read, called from 22 and 60 places respectively, almost all of them unrelated getters of the same shape. They may be called; they must never be detoured.

## Callers, and inlined copies

There are eight references to the latitude function: seven calls and one tail jump. No stored pointer to it exists. This matches the published source's eight callers one for one [binary: both builds] [source: published Firaxis SDK]. The caller identities are `[inferred]` from each call's surroundings:

| Caller (identified by shape) | References | Disposition |
|---|---|---|
| City: can construct a building; the result is compared with the building's latitude limits | 2 | **Rule** |
| Plot: can hold a bonus; the result is compared with the bonus's latitude limits | 2 | **Rule** |
| Python wrapper: plot latitude (the tail jump) | 1 | **Rule**: every Python reader, map scripts included |
| Plot: set the feature type. It scales by nine eighths, then multiplies by the number of art varieties and divides by ninety | 1 | **Cosmetic**: art variety |
| Text: building requirements help | 2 | **Text only** |

**No inlined copy was found** [binary: both builds]. Four checks were run, each over the whole `.text`:

1. **Percent divisions by a grid field.** There are 76 places that multiply by one hundred and then divide. Only the latitude function's two divide by a map width or height field.
2. **Direct reads of the latitude fields.** No code reads the map's top or bottom latitude field directly within eight instructions of loading the global map pointer. The positive control for this check is the latitude function's own wrap-flag reads, which it found.
3. **Calls to both getters.** Three other functions call both the top and the bottom getter. None of them does any latitude arithmetic: two compare or pass the values of unrelated folded getters, and one uses them as a switch index.
4. **Stored pointers.** No stored pointer to the latitude function exists in any section.

The direct-read check looks only within a fixed window. Its limit is that a read placed far from the pointer load would be missed. The arithmetic and getter checks do not have that limit.

## What must be detoured

**One detour covers every site: the latitude function at RVA 0x0017EAC0.** There are no accepted gaps [binary: both builds].

## Hashed signatures

There is one window per build, at the function's entry. It is 64 bytes long, and 60 of them are compared, with 30 distinct values. The four masked bytes are the base-relocation slot of the global map pointer. A masked scan of the whole `.text` finds the window exactly once, at the entry [binary: both builds].

The GOG and Steam windows carry the same RVA, mask and SHA-256, because the `.text` sections are identical. Both were generated with civ4-mod-loader's `tools/hash-signature.py`, from raw files that stay on the maintainer's machine, and both pass its `check`.

The `.sighash` files are committed under `signatures/dll-bts-gog-4a0c246c/` and `signatures/dll-bts-steam-53674f83/` (one directory per build). The loader publishes no windows for a game DLL, so both images are listed in `signatures/no-loader-windows.txt` with the loader pin, which `make check-signatures` requires and holds (a stale line fails).

## Related

- [FIX-002: Latitude delivery](./architecture/adrs/fix/FIX-002-latitude-delivery.md)
- [C2C game DLL coverage read (Spike L3)](./latitude-coverage-c2c.md)
- [Parent: docs](./INDEX.md)
