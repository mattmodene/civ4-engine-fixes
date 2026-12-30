# Regenerating the FIX-001 test saves

**Purpose**: The recipe for the saves the FIX-001 saves session loads: their shape, and how to make them again. No save, record or hash is kept in this repository (owner decision D5, 2026-12-02); the saves and the records of what was made live under the driver's output root.
**Last Updated**: 2026-12-02
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Shape

Eight empty saves, made by the size probe map script (`harness/probe/SizeProbe.py`) at an exact plot size. The plan itself is `PLAN` in `saves_plan.py`; print it with `python3 -I harness/fix001/saves_plan.py --table`.

| Save | Plots (w x h) | Probe | Serves |
|---|---|---|---|
| civml-tall-232x208 | 232 x 208 | stock | rows above 207, wide |
| civml-tall-128x300 | 128 x 300 | stock | tall, scale 6 |
| civml-tall-128x400 | 128 x 400 | stock | tall, scale 5 |
| civml-mk-132x88 | 132 x 88 | land to the top | overlay control |
| civml-mk-256x204 | 256 x 204 | land to the top | overlay, 204 rows |
| civml-mk-400x128 | 400 x 128 | land to the top | overlay, wide |
| civml-mk-232x224 | 232 x 224 | land to the top | overlay, above 207 rows |
| civml-mk-128x400 | 128 x 400 | land to the top | overlay, tall |

The map script is `SizeProbe`. Saves made before the rename name it `C2C_SizeProbe`; the driver accepts both. The land-to-the-top probe is made from the stock one by `harness/probe/make_landfull_probe.py` (output under `<work>/saves-prep/probe`).

Marker lists (the five marker plots per size) are made by `place-markers`; the two committed examples are `tests/harness/fixtures/civml-mk-*-markers.txt`.

## The sessions' older saves

The unattended `spike run` is gone (the loader's spike harness was deleted on 2026-12-02), and with it `make-save`'s big-save default: **every probe save is now made with an explicit `--probe-size` and `--name`** (`make-save --probe-size` refuses a missing name). The saves phases B, C0 and D also load these, which are not in `saves_plan.py`'s `PLAN`:

| Save | Plots (w x h) | Made with |
|---|---|---|
| civml-spike-52k | 256 x 204 | `civ4-test spike make-save --name civml-spike-52k --probe-size 256x204` |
| civml-spike-wide-232x204 | 232 x 204 | `civ4-test spike make-save --name civml-spike-wide-232x204 --probe-size 232x204` |
| civml-spike-204rows-128x204 | 128 x 204 | `civ4-test spike make-save --name civml-spike-204rows-128x204 --probe-size 128x204` |
| civml-spike-208x128-terrain | 208 x 128 | not a probe save: a map with relief (hills and peaks, about 530 peaks, 1,677 hills, 4,435 flat and 19,982 ocean plots), made by hand at that exact size. Phase D's oracle needs relief, which the probe does not make. **Not regenerable; the artifact is the save, pinned by its hash** (owner decision, 2026-12-02). The seed was never recorded and is **not recoverable**. The save's header names the map script `C2C_SizeProbe` (read on 2026-12-02 from the file the game wrote, as data: the setup strings beside the game name; the `civml-spike-208x128` probe save carries the same header). [inferred] That is the script chosen at game setup, not what shaped the relief: the probe script paints no relief, so the hills and peaks were made by hand afterwards, which the description above also says; the editing tool is not recorded. Pin: the sha256 of the whole file (1,246,918 bytes), which begins `d4428f8722` and ends `65e8022f`; the full 64-digit value is kept in the local work folder, in `games/Civ4/work/saves-prep/run/verdicts.md` (hashes live in `work/`, owner decision), and is not written out in this repository. A backup copy is kept at `games/Civ4/work/saves-backup/civml-spike-208x128-terrain.CivBeyondSwordSave`, outside every repository, because the game's saves directory held the only copy; check it against the pin before use. To use it, check the hash first; if the file is lost, any 208 x 128 map with hills and peaks serves Phase D's oracle, but it is a different map and the phase's recorded results do not transfer. An optional read-only REPL query in a coming session can confirm the map script name through the game, but it is not needed for the pin |
| civml-spike, civml-spike-large | stock sizes | `make-save` with no `--probe-size` (the plain save), and `--large` (FlexibleSpace on Giant); not used by the phases |

## Make them again

Set the configuration first (`harness/local.ini.example`). Then, for each save, run the printed command without `--dry-run`; `saves_plan.py --commands` prints all of them:

    python3 -I harness/fix001/saves_plan.py --commands

`make-save` asks the operator to start the game by hand and pick the map script; `place-markers` then writes the marker list. Hashes of what was made are read from the manifest of the run, not from this repository. Every run's output goes under the output root, outside every repository.

## The view calibration (`view.json`)

`<work>/saves-prep/run/view.json` records where the minimap sits on this screen: the `search` rectangle the overlay check measures in, the `background` colour, an optional `panel` (the whole minimap panel interior) and the `reference` picture it was read from. Those are pixel positions at one screen resolution and window layout, so the file is machine-specific. It stays in the output root and is never kept in a repository, and it is not part of the recipe above.

Phases C and B stop at preflight when it is missing ("phase C0 writes it"). Phase C0 recreates it: its first overlay step captures a picture of the whole-grid minimap, the driver prints `VIEW NEEDED: read <picture> ... and write <path> as ...`, and whoever reads the picture (it must show the game, not a loading screen) writes the JSON in that shape. Calibrate again after any change of resolution, window size or minimap placement; `panel` is needed when the marker pair is judged misplaced inside `search` only (the driver says so).
