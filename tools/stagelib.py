# tools/stagelib.py
#
# Purpose: the pieces the release and the agent-automation gates share (CEF-005 items 5 and 30): the automation marker, the test
#          build's oracle marker and its strings (CEF-006 item 5; check-no-oracle.py and release.py read them from here), the
#          strict `key=value` parser that stage.ini, the sidecar and the default configuration are read with, the SemVer grammar
#          of HOST-007 item 9, and the repository's one version source, the ENGINE_FIXES_VERSION file, from which `stage.ini`'s
#          `producer_version`, both release archives' names and the package check's comparison are all read. Imported by
#          tools/check-automation-package.py, tools/check-no-automation.py and tools/release.py; `python3 -I` puts no script
#          directory on sys.path, so each of them inserts its own directory first.
# Authors: Matt Modene (@mattmodene)

import io
import os
import re
import zipfile

MARKER = "CIV4CEF-TEST-AUTOMATION"   # equals CIV4CEF_AUTOMATION_MARKER in modules/automation/marker.h (check-no-automation --check-header)

# The test build's oracle (modules/minimap/core/oracle.h): ORACLE_MARKER is the one string a test build must hold (check-no-oracle
# --require, check-test-stage) and ORACLE_NEEDLES is every string no release artefact may hold (check-no-oracle, release.py, CEF-006
# item 5). A DLL that holds the oracle's code holds its strings.
ORACLE_MARKER = "CIV4CEF-TEST-ORACLE"
ORACLE_NEEDLES = [
    ORACLE_MARKER,
    " oracle: stride=",
    " max-normal-diff-micro=",
    " max-byte-diff=",
    " normal-samples=",   # the rest of the oracle line's field names (oracle.cpp, format_oracle_report)
    " normal-mismatch=",
    " nonflat=",
    " h-min=",
    "CIV4CEF-TEST-PROBE",   # the Steam probe (modules/minimap/core/probe.h)
    " probe window=",
    " probe edge=",
    " probe progress ",
    "CIV4CEF-TEST-FILL",    # the per-fill timing line (modules/minimap/core/oracle.h, format_fill_timing)
    "CIV4CEF-TEST-TRACE",   # the fill and texture trace (modules/minimap/core/fill_trace.h; FIX-001 rows 15 and 24)
    " reset n=",            # the device-reset trace's field (modules/reset-trace/core/reset_trace.h; FIX-001 row 24)
    "testbuild-",   # the name prefix of a test-only engine window (tools/gen-sigtable.py), such as the oracle's sampler
]

# SemVer 2.0.0 with PACK-001 item 15's numeric rules: three numeric parts of any length without a leading zero, a numeric
# pre-release identifier without a leading zero, build identifiers of any form; 1 or more bytes, no overall limit (HOST-007 item 9).
_PRE_ID = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                    r"(-" + _PRE_ID + r"(\." + _PRE_ID + r")*)?(\+[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?\Z")

# The version source: one line, a SemVer string, at the repository root.
VERSION_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ENGINE_FIXES_VERSION")


def read_version(path=VERSION_FILE):
    """The repository's version: the one line of the ENGINE_FIXES_VERSION file. Raises ValueError (naming the file) when it is missing,
    is not exactly one line, or is not a SemVer string of HOST-007 item 9's grammar (1 or more bytes, no upper limit)."""
    try:
        with open(path, "r", encoding="ascii", newline="") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError("cannot read the version source %s: %s" % (path, e))
    if not text.endswith("\n") or text.count("\n") != 1:
        raise ValueError("%s must hold exactly one line" % path)
    v = text[:-1]
    if not SEMVER.match(v):
        raise ValueError("%s: %r is not a SemVer string" % (path, v))
    return v


def parse_ini(text):
    """The strict subset this repository's stage files use: [section], key=value, # comments. Returns {section: {key: value}}
    and a list of faults (a key before a section, a repeated key with another value)."""
    sections, faults, cur = {}, [], None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = line[1:-1]
            if cur in sections:
                faults.append("line %d: a second [%s]" % (n, cur))
            sections.setdefault(cur, {})
            continue
        if "=" not in line:
            faults.append("line %d: not a key=value line" % n)
            continue
        if cur is None:
            faults.append("line %d: a key before any section" % n)
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if k in sections[cur] and sections[cur][k] != v:
            faults.append("line %d: key %s repeated with another value" % (n, k))
        sections[cur][k] = v
    return sections, faults


def files_under(path):
    """PATH if it is a file; otherwise every file under it, directories walked in byte order."""
    if os.path.isdir(path):
        for root, dirs, names in os.walk(path):
            dirs.sort()
            for n in sorted(names):
                yield os.path.join(root, n)
    else:
        yield path


def expand(label, data):
    """(label, bytes) for DATA, or, when it is a zip archive, for every member (label `archive!member`), recursively, so a
    marker inside a compressed or nested member is found in its own bytes. bytes is None when an archive cannot be read."""
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                members = [(i.filename, z.read(i)) for i in z.infolist() if not i.is_dir()]
        except (zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError) as e:
            yield "%s: %s" % (label, e), None
            return
        for name, blob in members:
            yield from expand("%s!%s" % (label, name), blob)
        return
    yield label, data


def blobs(path):
    """(label, bytes) for every file under PATH, a .zip archive expanded into its members. bytes is None for a file or archive
    that cannot be read, so a caller reports it and never passes it as clean."""
    for fpath in files_under(path):
        try:
            with open(fpath, "rb") as f:
                data = f.read()
        except OSError as e:
            yield "%s: %s" % (fpath, e), None
            continue
        yield from expand(fpath, data)


def marker_encodings(data):
    """The encodings (ASCII, UTF-16LE) in which DATA holds the automation marker; empty when it holds none."""
    return [enc for enc in ("ascii", "utf-16-le") if MARKER.encode(enc) in data]


def oracle_hits(data):
    """[(needle, encoding)] for every oracle string DATA holds, as ASCII or UTF-16LE; empty when it holds none."""
    return [(n, enc) for n in ORACLE_NEEDLES for enc in ("ascii", "utf-16-le") if n.encode(enc) in data]
