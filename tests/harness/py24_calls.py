"""The runtime half of the Python 2.4 check over what the game runs from this repository; conftest fails a test on a finding.

Watched: the harness files listed in tools/py24-files.txt, and the in-game code held in strings, which the tests compile as ``<request>``,
``<console-load>``, ``<repl>``, ``<template>`` or ``<game>`` (``game_python``). AgentRepl is held to it in civ4-debug-tools.
"""

from __future__ import annotations

import importlib.util

from support import ROOT, py24_file

_spec = importlib.util.spec_from_file_location("py24_runtime", py24_file("py24_runtime"))
_runtime = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_runtime)

_LISTED = (line.split("#", 1)[0].strip() for line in (ROOT / "tools" / "py24-files.txt").read_text().splitlines())
NAMES = ["<request>", "<console-load>", "<repl>", "<template>", "<game>"]
RECORDER = _runtime.install([ROOT / line for line in _LISTED if line.startswith("harness/")] + NAMES)
