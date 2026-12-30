# Register audit of the detoured functions

**Purpose**: For each function a module of this repository detours or patches a call to: which volatile registers the original leaves alone, whether a caller relies on one the replacement changes, and when to look again.
**Last Updated**: 2026-12-28
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

A caller compiled together with a function may keep using a register that the function never writes, whatever the calling convention allows. The loader's module author guide, "Before you detour a function" (civ4-mod-loader), holds the rule. This document holds the answers for this repository's functions. An answer belongs to the DLL or exe build it was read on.

Static reading only, under permission entry `civ4`; nothing was run in the game. Binary-derived: Civ4BeyondSword.exe (GOG, PE TimeDateStamp 0x4a0c27e6; Steam, 0x53869b61), the stock `CvGameCoreDLL.dll` (GOG 0x4a0c246c, Steam 0x53674f83) and the Caveman2Cosmos `CvGameCoreDLL.dll` (r11689, 0x6b0e8f09), 2026-12-28.

## Result

No caller relies on a register that a replacement changes. No fix is needed.

The fault itself is real in the Caveman2Cosmos DLL `[binary: C2C DLL r11689]`: `CvPlot::isRiverCrossing` (RVA `0x40c280`) writes only EAX, EDX and flags, and `CvPlot::movementCost` keeps ECX across its call at `0x426449`, using it in the call at `0x426453`. It is the only one of the 12 direct call sites that reads such a register. No module here detours it. The exe also passes arguments in EBX, EDI, ESI and EAX between its own functions, so the same fault is possible there `[binary: GOG exe]`.

## Per function

"Replacement changes" means besides the EAX result, as read in the compiled module of that day.

| Module and function | Callers | The original leaves alone | Replacement changes | Verdict |
|---|---|---|---|---|
| `c2c-latitude`: `CvPlot::getLatitudeMinutes`, RVA `0x40e7a0` `[binary: C2C DLL r11689]` | 4 calls; no jump, no stored address | No integer register. No SSE or x87 instruction of its own, but it makes virtual calls | ECX, EDX, XMM0, flags; more through the loader's `map_state` and the original | **No reliance.** ECX and EDX are overwritten at all 4 sites. SSE was followed up through 423 functions, 1,931 call sites and 69 switches: no read, nothing undecided |
| `bts-latitude`: the stock plot latitude getter, RVA `0x17eac0` in both builds `[binary: stock DLL]` | 7 calls; 1 tail jump from a wrapper reached by one stored address | SSE, MMX, x87 | ECX, EDX, XMM0, flags | **No reliance.** The integer registers are written on every path; the only SSE decodes in the DLL are jump-table data; the replacement has no x87 instruction |
| `minimap`: texture create, GOG `0x47a090`, Steam `0x47a430` | 2 calls | SSE, MMX only | ECX, EDX, XMM0 to XMM7, flags | **No reliance**, both builds (the exe reads neither; see below) |
| `minimap`: texture fill, GOG `0x479bb0`, Steam `0x479f50` | 3 calls | SSE, MMX only | the same | **No reliance**, both builds |
| `pak-mapping`: the patched call, GOG `0x4084c6`, Steam `0x408936` | the one call | not applicable: the stub runs before the target | XMM0, and possibly more through the loader's log call | **No reliance.** The stub saves the eight general registers and EFLAGS, not x87 or SSE ([fix design](./pak-mapping-fix-design.md)) |
| `reset-trace` (test build only): the renderer's `Recreate`, GOG `0x9a4f90` | 3 calls | SSE, MMX, x87 in its own code; it makes virtual calls | ECX, EDX, XMM0, XMM1, flags; more through the loader's log call | **No reliance** on GOG. Steam: the three call sites match; the whole function was not compared |
| `automation`: `setDLLIFace` | the exe's delay-import slot only | not applicable | plain convention | **No reliance by construction** `[inferred]`: the exe's compiler cannot see into another DLL. The call sites were not read |

**The exe reads no XMM or MMX register.** The GOG exe has 11 decoded lines naming an XMM register and 7 naming MMX, all in jump tables or their index tables `[binary: GOG exe]`. On Steam, the create and fill functions and the code at all their call sites match the GOG code once each under a mask hiding only addresses and call distances, and a reference search finds the same callers and no stored address `[binary: Steam 2014]`.

**The other direction** (our call to an original): create and fill read no register as a hidden input, and both restore EBX, ESI, EDI and EBP `[binary: GOG exe]`.

## Limits

- `c2c-latitude`: the callers were read on r11689 only. The adapter runs on any Caveman2Cosmos build its window matches. That window includes the function's first virtual call, so what the original leaves alone holds for every accepted build; who calls it does not.
- What the loader's own functions change when a replacement calls them was not listed; no verdict needs it.
- A caller that reaches a function through an address computed at run time cannot be found by this search.
- The exe's calls through its import slots were not read.
- The `minimap` replacement was read before its scale write moved to the loader's `data_write`. The verdicts for the two minimap functions rest on the original and the exe, not on which of ECX, EDX or XMM the replacement changes. The module build of 2026-12-28 after that move, and the `pak-mapping` release build, have no MMX, x87 or direction-flag-setting instruction (checked on our own DLLs).

## Open point

- A replacement macro in the loader's SDK, with a shared i686 test for register-keeping replacements. The trap it has to avoid: with the pinned clang, `no_caller_saved_registers` does not save ECX on a thiscall function.

## When to check again, and how

Check again when a hooked function or its window changes, when a module detours a new function, when `c2c-latitude` is to be trusted on another Caveman2Cosmos build, or when a replacement starts to change a register it did not (MMX or x87 above all).

1. **The original:** every instruction reachable from its entry, direct callees included. A register is at risk only if no path writes it. Treat an indirect or virtual call as ending the question for the volatile registers `[inferred: compiler behaviour]`.
2. **The callers:** search at every byte offset, not only decoded instructions, for call, jump and conditional-jump operands, and for the function's address as a 32-bit value in every section (tail calls, vtables, callbacks). From each site follow every path until the register is written, read or the function returns. Follow switches through their tables, and count anything not followed as undecided.
3. **The replacement:** read the compiled release and test builds.
4. **Controls:** the check must find the `movementCost` case above, and must find that `isValidDomainForAction` in the same DLL leaves EDX alone; an earlier tool that missed a switch or a depth limit reported clean results it had not earned.
