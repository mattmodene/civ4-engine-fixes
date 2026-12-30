#!/usr/bin/env python3
# tests/tools/test_check_sidecars.py
#
# Purpose: `make selftest-sidecars` (CML-005 item 8c; generalised from civ4-engine-fixes' test of the same name): the self-test of
#          the kit's sidecar check, tools/check-sidecars.py, a kit file of role `gate-fixture` that runs from the listed kit files
#          alone. It makes a small synthetic consumer tree in a scratch directory (three modules, each with a sidecar, a default
#          section, a module.mk and sources, a stage manifest, a signature-image folder and the descriptor files a module host
#          would have read back), requires the unmodified tree to pass (exit 0), and plants one fault at a time, requiring exit 1
#          and the fault named with its module: each descriptor field in both directions, identities both ways, the build labels,
#          the default section, the ABI rule (each step 1.1 to 1.7, helpers, and the table against the SDK headers), the `mods`
#          rule, the announced capabilities, the manifest, the --dest-dir and --images-dir arguments and a staged copy. Then it
#          calls `read_sidecar` directly over SDK-004's value grammars (item 4 and item 7), one change at a time. Nothing of the
#          real engine or of any consumer is read; the corpus is `tests/tools/test_sidecar_corpus.py`.
#          Usage: test_check_sidecars.py        (no arguments)
# Authors: Matt Modene (@mattmodene)

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(os.path.dirname(HERE))   # the loader's root, or the root of the kit-only tree
CHECK = os.path.join(KIT, "tools", "check-sidecars.py")
RESULTS = []

SIDECARS = {
    "demo": "modules/demo/demo.module.ini",
    "adapt": "adapters/adapt/adapt.module.ini",
    "pinned": "modules/pinned/pinned.module.ini",
}

DEMO_SIDECAR = """# the synthetic exe module
[module]
format=1
name=demo
file=demo.dll
version=0.1.0
abi_required=1.0
title=Demo module
source=synthetic
target_kind=exe
effect=presentation
state=derived
needs=none
mod_scope=any
exe_builds=aa-1,bb-2
capabilities=map-rows/1
summary=A synthetic module for the kit self-test.

[option.divider]
type=bool
default=true
title=Divider
exposure=user
summary=A synthetic option.

[option.quiet]
type=bool
default=false
title=Quiet
exposure=hidden
"""

ADAPT_SIDECAR = """[module]
format=1
name=adapt
file=adapt.dll
version=1.2.3
abi_required=1.3
title=Adapt
source=synthetic
target_kind=mod-dll
effect=gamestate
state=none
needs=gamedll-ready,session-gate,mod-adapter
mod_scope=any
exe_builds=any
capabilities=none
mods=base
"""

PINNED_SIDECAR = """[module]
format=1
name=pinned
file=pinned.dll
version=2.0.0
abi_required=1.0
title=Pinned
source=synthetic
target_kind=mod-dll
effect=gamestate
state=none
needs=gamedll-ready
mod_scope=identities
exe_builds=any
capabilities=none

[identity.one]
guid=8263f97a-31c1-4907-ba88-7df71fca058b
age=1
mod=

[identity.two]
guid=54aca6cd-5547-4bd9-b332-2c9c23d82eec
age=2
mod=Somemod
"""

DESCRIBE = {
    "demo": "name=demo\nversion=0.1.0\nabi_required=1.0\ntarget_kind=exe\neffect=presentation\nstate=derived\nneeds=none\nmod_scope=any\n",
    "adapt": "name=adapt\nversion=1.2.3\nabi_required=1.3\ntarget_kind=mod-dll\neffect=gamestate\nstate=none\n"
             "needs=gamedll-ready,session-gate,mod-adapter\nmod_scope=any\n",
    "pinned": "name=pinned\nversion=2.0.0\nabi_required=1.0\ntarget_kind=mod-dll\neffect=gamestate\nstate=none\nneeds=gamedll-ready\n"
              "mod_scope=identities\nidentity=8263f97a-31c1-4907-ba88-7df71fca058b:1\nidentity=54aca6cd-5547-4bd9-b332-2c9c23d82eec:2\n",
}

SOURCES = {
    "modules/demo/module.cpp": 'void init(const CivmlHostApi* api, void* self) { api->capability_set(self, "map-rows/1", 0, 0); }\n',
    "adapters/adapt/module.cpp": 'constexpr const char* kMods[] = {"base"};\n'
                                 "void init(const void* h) { mod_gate(h, kMods); map_watch(h); }\n",
    "modules/pinned/module.cpp": "void init() {}\n",
}

MODULE_MK = {"modules/demo/module.mk": "$(eval $(call add_dll,demo,x,sigtable-exe))\n", "adapters/adapt/module.mk": "# none\n",
             "modules/pinned/module.mk": "# none\n"}

INIS = {"modules/demo/demo.ini": "[demo]\nenabled=true\ndivider=true\n", "adapters/adapt/adapt.ini": "[adapt]\nenabled=true\n",
        "modules/pinned/pinned.ini": "[pinned]\nenabled=true\n"}

MANIFEST = "".join("file build/%s.dll civ4ml/modules/%s.dll\nsidecar %s civ4ml/modules/%s.module.ini\nconfig %s civ4ml/civ4ml.ini\n"
                   % (n, n, SIDECARS[n], n, os.path.dirname(SIDECARS[n]) + "/" + n + ".ini") for n in SIDECARS)


def read(p):
    with open(p, "r", encoding="latin-1") as f:
        return f.read()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="latin-1", newline="") as f:
        f.write(text)


def fresh(scratch):
    """A scratch consumer tree. Returns (root, describe_dir)."""
    shutil.rmtree(scratch, ignore_errors=True)
    root = os.path.join(scratch, "root")
    desc = os.path.join(scratch, "describe")
    texts = {SIDECARS["demo"]: DEMO_SIDECAR, SIDECARS["adapt"]: ADAPT_SIDECAR, SIDECARS["pinned"]: PINNED_SIDECAR,
             "tools/stage-manifest.txt": MANIFEST}
    for group in (texts, SOURCES, MODULE_MK, INIS):
        for rel, text in group.items():
            write(os.path.join(root, rel), text)
    for label in ("exe-aa-1", "exe-bb-2", "dll-other"):
        os.makedirs(os.path.join(root, "signatures", label))
    for n, text in DESCRIBE.items():
        write(os.path.join(desc, n + ".describe"), text)
    return root, desc


def run(root, desc, extra=()):
    p = subprocess.run([sys.executable, "-I", "-B", CHECK, "--manifest", os.path.join(root, "tools", "stage-manifest.txt"),
                        "--describe-dir", desc, "--root", root, *extra], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def edit(path, old, new):
    text = read(path)
    assert old in text, "plant text %r not in %s" % (old, path)
    write(path, text.replace(old, new, 1))


def case(scratch, label, plant, expect, extra=()):
    """Plant one fault; require exit 1 and `expect` (a regex) in the output."""
    root, desc = fresh(scratch)
    plant(root, desc)
    rc, out = run(root, desc, extra)
    ok = rc == 1 and re.search(expect, out) is not None
    RESULTS.append((label, ok))
    if not ok:
        print("FAIL %s: exit %d, expected exit 1 and /%s/\n%s" % (label, rc, expect, out))


def case_passes(scratch, label, plant):
    root, desc = fresh(scratch)
    plant(root, desc)
    rc, out = run(root, desc)
    RESULTS.append((label, rc == 0))
    if rc != 0:
        print("FAIL %s: exit %d\n%s" % (label, rc, out))


def declaring(abi, code, lib_header=None):
    """A plant on the `demo` module: its sidecar and descriptor declare `abi`, `code` is appended to its source, and `lib_header`,
    when given, is written as lib/gate/gate.h, a consumer's header-only library."""
    def plant(root, desc):
        src = os.path.join(root, "modules/demo/module.cpp")
        if abi != "1.0":
            edit(os.path.join(root, SIDECARS["demo"]), "\nabi_required=1.0\n", "\nabi_required=%s\n" % abi)
            edit(os.path.join(desc, "demo.describe"), "abi_required=1.0", "abi_required=%s" % abi)
        write(src, read(src) + code)
        if lib_header is not None:
            write(os.path.join(root, "lib", "gate", "gate.h"), lib_header)
    return plant


def abi_step_cases(scratch):
    """The ABI rule's steps 1.4 to 1.7 (SDK-001 item 11.2), direct calls and helpers."""
    def step(label, code, abi, below, what, lib_header=None):
        case(scratch, "%s: abi_required %s is too low" % (label, below), declaring(below, code, lib_header),
             r"demo: abi_required is '%s', the module calls the host's %s, so it requires %s \(ABI %s appended it\)"
             % (re.escape(below), what, re.escape(abi), re.escape(abi)))
        case_passes(scratch, "%s: abi_required %s passes" % (label, abi), declaring(abi, code, lib_header))

    def fn(body):
        return "\nstatic void probe(const CivmlHostApi* api, CivmlModule* self) { %s }\n" % body

    service = fn('api->py_service_register(self, "demo/1", 0, 0);')
    offset = fn('api->field_offset(self, "CvPlot::m_iX", 0);')
    info = fn('api->field_info(self, "CvPlot::m_iX", 0);')
    data = fn('api->data_symbol(self, "gSomething", 0);')
    step("py_service_register", service, "1.4", "1.3", "py_service_register")
    step("field_offset", offset, "1.5", "1.4", "field_offset")
    step("field_info", info, "1.6", "1.5", "field_info")
    step("data_symbol", data, "1.6", "1.5", "data_symbol")
    claim = fn("api->data_claim(self, 0, 4);")
    write_call = fn("api->data_write(self, 0, 0, 0, 4);")
    step("data_claim", claim, "1.7", "1.6", "data_claim")
    step("data_write", write_call, "1.7", "1.6", "data_write")
    step("a saved function pointer", fn("auto f = api-> field_info; f(self, 0, 0);"), "1.6", "1.0", "field_info")
    step("civml_field_bind_int (sdk/civml_field.h)", fn('civml_field_bind_int(api, self, "A::b", 4, 0, 0);'), "1.6", "1.3", "field_info")
    step("civml_data_bind (sdk/civml_field.h)", fn('civml_data_bind(api, self, "g", 1, 4, 0);'), "1.6", "1.3", "data_symbol")
    step("a call in a consumer library's header", '\n#include "lib/gate/gate.h"\n', "1.6", "1.3", "field_info", lib_header=info)
    case_passes(scratch, "a consumer library's header that only names the functions in a comment or a string does not count",
                declaring("1.0", '\n#include "lib/gate/gate.h"\n', '// api->field_info(self)\nstatic const char* const k = "api->data_symbol";\n'))
    step("a call split over a continued line", fn("api-> \\\n field_info(self, 0, 0);"), "1.6", "1.0", "field_info")
    step("a call after a digit separator", fn("int n = 10'000; api->field_info(self, 0, 0);"), "1.6", "1.0", "field_info")

    def through_a_second_library(abi, include):
        def plant(root, desc):
            declaring(abi, '\n#include "lib/gate/gate.h"\n', lib_header=include)(root, desc)
            write(os.path.join(root, "lib", "deep", "deep.h"), info)
        return plant

    deep = '#include "lib/deep/deep.h"\n'
    case(scratch, "a library included only by a library counts", through_a_second_library("1.3", deep),
         r"demo: abi_required is '1\.3', the module calls the host's field_info, so it requires 1\.6")
    case_passes(scratch, "a library included only by a library passes at 1.6", through_a_second_library("1.6", deep))
    case_passes(scratch, "an include in a library's comment takes no library", through_a_second_library("1.0", "/*\n" + deep + "*/\n"))
    case_passes(scratch, "a comment continued onto the next line does not raise the ABI",
                declaring("1.0", "\n// see \\\r\n api->field_info(self)\n"))
    case_passes(scratch, "the functions named in a raw string do not raise the ABI",
                declaring("1.0", '\nstatic const char* const kRaw = R"x(" api->field_info(self) )x";\n'))
    case_passes(scratch, "names that only contain a function's name do not raise the ABI",
                declaring("1.0", fn("self->p->field_info_count = 0; self->p->field_offsets = 0; my_civml_data_bind(api);")))
    step("the highest step wins: 1.6 with 1.7", info + write_call.replace("probe", "probe2"), "1.7", "1.6", "data_write")
    step("the highest step wins: 1.4 with 1.6",service + info.replace("probe", "probe2"), "1.6", "1.4", "field_info")
    step("the highest step wins: 1.3 with 1.5", fn("api->map_watch(self, 0, 0);") + offset.replace("probe", "probe2"), "1.5", "1.3", "field_offset")
    step("the highest step wins: 1.1 with 1.4", fn("mod_gate(self, api);") + service.replace("probe", "probe2"), "1.4", "1.1", "py_service_register")
    named = ("api->py_service_register api->field_offset api->field_info api->data_symbol civml_field_bind_int civml_data_bind "
             "api->data_claim api->data_write "
             "map_watch mod_folder mod_gate(")
    case_passes(scratch, "the host functions and helpers named only in comments do not raise the ABI",
                declaring("1.0", "\n// %s\n/* %s\n */\n" % (named, named)))
    case_passes(scratch, "the host functions and helpers named only in string literals do not raise the ABI",
                declaring("1.0", '\nstatic const char* const kNames = "%s";\n' % named))
    case_passes(scratch, "a module's own variables named like the functions from 1.4 on do not raise the ABI",
                declaring("1.0", "\nstatic int field_offset, field_info, data_symbol, py_service_register, data_claim, data_write;\n"))

    # The table against the headers it mirrors: every function a later minor appended to CivmlHostApi has its step, and so does
    # every helper of sdk/civml_field.h that calls one.
    checker = load_reader()
    header = read(os.path.join(KIT, "sdk", "civml_sdk.h"))
    table = header[header.index("typedef struct CivmlHostApi {"):header.index("} CivmlHostApi;")]
    appended = dict((name, abi) for name, abi in re.findall(r"(\w+);\s*/\*[^\n]*?\(ABI (1\.[1-9][0-9]*)\)", table))
    helpers = {}
    field_h = checker.strip_c(read(os.path.join(KIT, "sdk", "civml_field.h")), keep_strings=False)
    for body in re.split(r"^CIVML_FIELD_FN ", field_h, flags=re.M)[1:]:
        name = re.search(r"(\w+)\s*\(", body).group(1)
        for called in re.findall(r"\bapi->(\w+)\s*\(", body):
            if called in appended:
                helpers[name] = appended[called]
    RESULTS.append(("the headers are read: 9 appended functions and 2 helpers", len(appended) == 9 and len(helpers) == 2))
    for name, abi in sorted(list(appended.items()) + list(helpers.items())):
        code = "\nstatic void p(const CivmlHostApi* api) { %s }\n" % (("api->%s(0);" if name in appended else "%s(api);") % name)
        got = checker.required_abi(checker.strip_c(code, keep_strings=False), [])[0]
        RESULTS.append(("the ABI table covers %s (%s)" % (name, abi), got == abi))
        if got != abi:
            print("FAIL the ABI table gives %s for %s, appended in %s" % (got, name, abi))


def load_reader():
    """tools/check-sidecars.py as a module (its name has a dash), for the direct tests of `read_sidecar`."""
    spec = importlib.util.spec_from_file_location("check_sidecars", CHECK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def reader_cases():
    """`read_sidecar` against SDK-004's value grammars (items 4 and 7), called directly on the synthetic sidecar with one change each:
    a control that must read clean, and a plant that must name the reason word."""
    rd = load_reader()
    base = DEMO_SIDECAR

    def faults(text):
        return rd.read_sidecar(text, "demo")[1]

    def ok(label, text):
        f = faults(text)
        RESULTS.append(("reader accepts: " + label, f == []))
        if f:
            print("FAIL reader accepts %s: %s" % (label, f))

    def bad(label, text, word):
        f = faults(text)
        hit = any(x.startswith(word) for x in f)
        RESULTS.append(("reader refuses %s with %s" % (label, word), hit))
        if not hit:
            print("FAIL reader refuses %s: wanted %s, got %s" % (label, word, f))

    def rep(old, new):
        assert base.count("\n" + old) == 1, old   # at a line start: the header comment quotes some of the keys
        return base.replace("\n" + old, "\n" + new)

    def opt(body):   # an extra option section appended to the sidecar
        return base + "\n[option.extra]\n" + body

    ok("the synthetic sidecar", base)
    # the module name (item 4): `loader` is the loader's own name; `profile` and `profile.*` were reserved for a retired concept and are now ordinary names
    ok("a module named profile", rep("name=demo", "name=profile"))
    ok("a module named profile.tools", rep("name=demo", "name=profile.tools"))
    bad("a module named loader", rep("name=demo", "name=loader"), "bad-name")
    bad("a module named LOADER", rep("name=demo", "name=LOADER"), "bad-name")
    # the list words (item 4): `none` is the empty list of needs and capabilities, `any` of exe_builds, and neither word crosses over
    ok("needs=none", rep("needs=none", "needs=none"))
    ok("needs as a list in bit order", rep("needs=none", "needs=gamedll-ready,python-ready"))
    bad("needs=any", rep("needs=none", "needs=any"), "bad-needs")
    bad("needs out of bit order", rep("needs=none", "needs=python-ready,gamedll-ready"), "bad-needs")
    bad("needs=none inside a list", rep("needs=none", "needs=none,python-ready"), "bad-needs")
    ok("capabilities=none", rep("capabilities=map-rows/1", "capabilities=none"))
    bad("capabilities=any", rep("capabilities=map-rows/1", "capabilities=any"), "bad-capabilities")
    ok("exe_builds=any", rep("exe_builds=aa-1,bb-2", "exe_builds=any"))
    bad("exe_builds=none", rep("exe_builds=aa-1,bb-2", "exe_builds=none"), "bad-exe-builds")
    # the reserved words are refused in any letter case (SDK-004 item 4)
    for word in ("None", "NONE", "Any", "ANY"):
        bad("exe_builds=" + word, rep("exe_builds=aa-1,bb-2", "exe_builds=" + word), "bad-exe-builds")
        bad("exe_builds=aa-1," + word, rep("exe_builds=aa-1,bb-2", "exe_builds=aa-1," + word), "bad-exe-builds")
        bad("exe_builds=" + word + ",zz-9", rep("exe_builds=aa-1,bb-2", "exe_builds=" + word + ",zz-9"), "bad-exe-builds")
        bad("capabilities=" + word, rep("capabilities=map-rows/1", "capabilities=" + word), "bad-capabilities")
        bad("capabilities=" + word + " inside a list", rep("capabilities=map-rows/1", "capabilities=a/1," + word), "bad-capabilities")
    bad("exe_builds=aa-1,none", rep("exe_builds=aa-1,bb-2", "exe_builds=aa-1,none"), "bad-exe-builds")
    bad("exe_builds=none,zz-9", rep("exe_builds=aa-1,bb-2", "exe_builds=none,zz-9"), "bad-exe-builds")
    bad("exe_builds=any inside a list", rep("exe_builds=aa-1,bb-2", "exe_builds=any,aa-1"), "bad-exe-builds")
    bad("exe_builds out of order", rep("exe_builds=aa-1,bb-2", "exe_builds=bb-2,aa-1"), "bad-exe-builds")
    # the verdict order across sections (item 4: the meaning from the top of the file down, then the end-of-file words): the earliest section's
    # fault is the first one listed, whichever kind of fault it is
    def first(label, text, word):
        f = faults(text)
        RESULTS.append(("reader's first fault for %s is %s" % (label, word), bool(f) and f[0].startswith(word)))
        if not f or not f[0].startswith(word):
            print("FAIL reader first fault for %s: wanted %s, got %s" % (label, word, f))

    # A digit string of any length is answered by the key's reason word (Python refuses int() over 4300 digits).
    huge = "1" + "1" * 5000
    two = rep("format=1", "format=2").replace("target_kind=exe", "target_kind=mod-dll")
    bad("a confirmed build with a 5001-digit age",
        two.replace("\nmod_scope=any\n", "\nmod_scope=any\nconfirmed_builds=0123abcd-4567-89ab-cdef-0123456789ab-%s\n" % huge),
        "bad-confirmed-builds")
    bad("an identity with a 5001-digit age",
        rep("mod_scope=any", "mod_scope=identities") + "\n[identity.a]\nguid=8263f97a-31c1-4907-ba88-7df71fca058b\nage=%s\nmod=\n" % huge, "bad-age")
    bad("a 5001-digit arena_budget_bytes", rep("capabilities=map-rows/1", "arena_budget_bytes=%s\ncapabilities=map-rows/1" % huge), "bad-arena-budget")
    bad("a 5001-digit abi_required", rep("abi_required=1.0", "abi_required=1.%s" % huge), "bad-abi")
    option = "\n[option.big]\ntype=%s\ndefault=%s\ntitle=T\nexposure=user\n%s=%s\n"
    bad("a 5001-digit min", base + option % ("int", "0", "min", huge), "bad-option-min")
    bad("a 5001-digit max_len", base + option % ("text", "x", "max_len", huge), "bad-option-max-len")
    bad("a 5001-digit int default", base + option % ("int", huge, "max", "5"), "bad-option-default")
    value, why = rd.arena_budget(rep("capabilities=map-rows/1", "arena_budget_bytes=%s\ncapabilities=map-rows/1" % huge))
    RESULTS.append(("the memory gate's reader refuses a 5001-digit arena_budget_bytes", value is None and why is not None))
    first("a bad name before an unknown section", rep("name=demo", "name=bad name") + "\n[bogus]\nx=1\n", "bad-name")
    first("an unknown section before a later section's fault", base + "\n[bogus]\nx=1\n\n[option.a]\ntype=wat\n", "unknown-section")
    first("a bad name before a later option's unknown key", rep("name=demo", "name=bad name") + "\n[option.a]\ntype=bool\ndefault=true\ntitle=T\nexposure=user\nzz=1\n", "bad-name")
    first("a bad name before a repeated section", rep("name=demo", "name=bad name") + "\n[option.a]\ntype=bool\n\n[option.a]\ntype=bool\n", "bad-name")
    first("a repeated section before a later section's fault", base + "\n[option.a]\ntype=bool\ndefault=true\ntitle=T\nexposure=user\n\n[option.a]\ntype=bool\ndefault=true\ntitle=T\nexposure=user\n\n[bogus]\nx=1\n", "duplicate-section")
    first("a section's fault before the end-of-file inconsistent", rep("mod_scope=any", "mod_scope=any") + "\n[identity.a]\nguid=zz\nage=1\nmod=\n", "bad-guid")
    # the capability name (SDK-003 item 7): a-z 0-9 -, starting with a letter
    bad("a capability name starting with a digit", rep("capabilities=map-rows/1", "capabilities=1x/1"), "bad-capabilities")
    bad("a capability name with a dot", rep("capabilities=map-rows/1", "capabilities=a.b/1"), "bad-capabilities")
    # `arena_budget_bytes` (item 4): optional, 0 to 4294967295, a decimal with no leading zero
    for good in ("0", "65536", "4294967295"):
        ok("arena_budget_bytes=%s" % good, rep("format=1", "format=1\narena_budget_bytes=" + good))
    for wrong in ("", "00", "01", "+1", "-1", "0x10", "abc", "4294967296", "99999999999999999999"):
        bad("arena_budget_bytes=%r" % wrong, rep("format=1", "format=1\narena_budget_bytes=" + wrong), "bad-arena-budget")
    # the stem (item 4): `file` is `<stem>.dll` of the sidecar's own stem, and not a device name; the line is the key's
    bad("a file of another stem", rep("file=demo.dll", "file=other.dll"), "file-mismatch")
    bad("a file differing from the stem in case", rep("file=demo.dll", "file=Minimap.dll"), "file-mismatch")
    bad("a file that is a device name", rep("file=demo.dll", "file=nul.dll"), "bad-file")
    bad("a faulty key names its line", rep("file=demo.dll", "file=other.dll"), "file-mismatch: line %d:" % (base.split("\n").index("file=demo.dll") + 1))
    # the ABI range (item 4): each part a decimal 0 to 65535 with no leading zero
    ok("abi_required=65535.65535", rep("abi_required=1.0", "abi_required=65535.65535"))
    bad("a minor of 65536", rep("abi_required=1.0", "abi_required=1.65536"), "bad-abi")
    bad("a major of 65536", rep("abi_required=1.0", "abi_required=65536.2"), "bad-abi")
    bad("a five-digit part over the range", rep("abi_required=1.0", "abi_required=99999.2"), "bad-abi")
    bad("a leading zero", rep("abi_required=1.0", "abi_required=1.02"), "bad-abi")
    # `requires` and `mods` (SDK-004 item 4): optional, never compared with the descriptor; absent means none and any
    def key(line):
        return rep("format=1", "format=1\n" + line)

    ok("no requires and no mods (the synthetic module)", base)
    ok("requires=none", key("requires=none"))
    ok("a module named nonesuch (only the word none, in any letter case, is reserved)", key("requires=nonesuch"))
    ok("a module named any in requires (requires reserves none)", key("requires=any"))
    ok("a folder named none in mods (mods reserves any)", key("mods=none"))
    ok("requires of one name", key("requires=a"))
    ok("requires of names ascending in byte order", key("requires=B,a,a.b"))
    ok("requires of a name of 251 bytes (SDK-004 item 4)", key("requires=" + "x" * 251))
    ok("requires of a name that only starts like a device name", key("requires=com0,console,lpt10"))
    ok("requires of 20 names (no count cap)", key("requires=" + ",".join("m%02d" % i for i in range(20))))
    for label, v in (("an empty requires", ""), ("none inside a list", "none,a"), ("None as the whole value (the reserved word in any letter case)", "None"),
                     ("NONE as the whole value", "NONE"), ("None inside a list", "a,None"), ("NONE first in a list", "NONE,z"),
                     ("none last in a list", "a,none"), ("none in the middle of a list", "a,none,z"), ("a duplicate", "a,a"),
                     ("a duplicate that differs in case", "A,a"), ("a case duplicate apart in byte order", "B,a,b"),
                     ("names out of byte order", "b,a"), ("an uppercase name after lowercase", "a,B"), ("an empty member", "a,,b"),
                     ("a trailing comma", "a,"), ("a name with a space", "a b"), ("a name of 252 bytes", "x" * 252),
                     ("a device name", "con"), ("a device name with an extension", "a,nul.x"), ("a device name with trailing spaces", "CON .txt"),
                     ("the name loader", "loader"), ("the name LOADER", "a,LOADER"), ("a name with a slash", "a/b")):
        bad("requires: " + label, key("requires=" + v), "bad-requires")
    ok("mods=any", key("mods=any"))
    ok("mods of one folder", key("mods=Caveman2Cosmos"))
    ok("mods=base", key("mods=base"))
    ok("mods=Base (the unmodded game in any letter case)", key("mods=Base"))
    ok("mods=BASE", key("mods=BASE"))
    ok("mods of Base and a folder (byte order)", key("mods=Base,Foo"))
    ok("requires of names that differ by more than case", key("requires=B,a,c"))
    ok("mods of a folder and base (byte order)", key("mods=Caveman2Cosmos,base"))
    ok("mods of 20 folders (no count cap)", key("mods=" + ",".join("M%02d" % i for i in range(20))))
    for label, v in (("an empty mods", ""), ("a duplicate", "Foo,Foo"), ("a duplicate that differs in case", "Foo,foo"),
                     ("any mixed with a name", "any,Foo"), ("Any as the whole value (the reserved word in any letter case)", "Any"),
                     ("ANY as the whole value", "ANY"), ("Any inside a list", "Foo,Any"), ("ANY first in a list", "ANY,Foo"), ("a name with any", "Foo,any"), ("names out of byte order", "b,Foo"),
                     ("a folder with a leading space", "Foo, Bar"), ("a folder ending with a space", "Foo ,Bar"),
                     ("a folder ending with a dot", "Foo."), ("a folder of 256 bytes", "x" * 256), ("a slash in a folder", "a/b"),
                     ("a folder with a question mark", "a?b"),                      ("an empty member", "Foo,,bar"), ("a device name", "CON"), ("a device name with an extension", "Foo,lpt9.txt"),
                     ("a leading separator", ",Foo")):
        bad("mods: " + label, key("mods=" + v), "bad-mods")
    ok("mods of a folder with an inner space (PACK-001 item 15)", key("mods=Cave man"))
    ok("mods of a folder starting with a dot", key("mods=.hidden"))
    ok("mods of a folder of 255 bytes", key("mods=" + "x" * 255))
    bad("a non-ASCII byte in a folder", key("mods=caf\u00e9"), "bad-encoding")
    only = faults(key("mods=caf\u00e9"))
    RESULTS.append(("a file that is not ASCII yields bad-encoding alone (no meaning fault is read from it)", len(only) == 1 and only[0].startswith("bad-encoding")))
    if len(only) != 1:
        print("FAIL a non-ASCII file yields more than bad-encoding: %s" % only)
    bad("a repeated mods key with another value", key("mods=any\nmods=base"), "conflicting-key")
    # option names (item 7) and a missing type
    bad("an option name outside the grammar", rep("[option.divider]", "[option.Bad_Key]"), "bad-option-name")
    bad("an empty option name", rep("[option.divider]", "[option.]"), "bad-option-name")
    bad("an option with no type", rep("type=bool\ndefault=true", "default=true"), "missing-key")
    ok("an option summary over 200 bytes (no limit)", opt("type=bool\ndefault=true\ntitle=" + "t" * 81 + "\nexposure=user\nsummary=" + "x" * 201 + "\n"))
    ok("an option key of 65 bytes (no limit)", base + "\n[option." + "k" * 65 + "]\ntype=bool\ndefault=true\ntitle=t\nexposure=user\n")
    bad("an empty option summary", opt("type=bool\ndefault=true\ntitle=t\nexposure=user\nsummary=\n"), "bad-option-summary")
    ok("33 options (no count limit)", base + "".join("\n[option.o%d]\ntype=bool\ndefault=true\ntitle=t\nexposure=user\n" % i for i in range(33)))
    ok("a module title over 80 bytes (no limit)", rep("title=Demo module", "title=" + "T" * 81))
    ok("a module summary over 200 bytes (no limit)", rep("summary=A synthetic module for the kit self-test.", "summary=" + "S" * 201))
    ok("a default_order of any length", key("default_order=99999999999999999999"))
    ok("an exe_builds label over 32 bytes (no limit)", rep("exe_builds=aa-1,bb-2", "exe_builds=aa-1,bb-2," + "h" * 33))
    ok("more than 8 capabilities (no count limit)", rep("capabilities=map-rows/1", "capabilities=" + ",".join("c%d/1" % i for i in range(9))))
    ok("the version with no length limit", rep("version=0.1.0", "version=0.1.0+" + "b" * 80))
    ok("a sidecar over 16384 bytes (no whole-text limit)", base + "\n# " + "x" * 17000 + "\n")
    bad("a name that is a device name", rep("name=demo", "name=aux"), "bad-name")
    # int options
    ok("an int option", opt("type=int\ndefault=5\ntitle=t\nexposure=user\nmin=-10\nmax=10\n"))
    ok("an int option at the 32-bit limits", opt("type=int\ndefault=0\ntitle=t\nexposure=user\nmin=-2147483648\nmax=2147483647\n"))
    for label, body, word in (
            ("a min with a plus sign", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=+1\nmax=10\n", "bad-option-min"),
            ("a min with a leading zero", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=01\nmax=10\n", "bad-option-min"),
            ("a min of -0", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=-0\nmax=10\n", "bad-option-min"),
            ("a min below the 32-bit range", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=-2147483649\nmax=10\n", "bad-option-min"),
            ("a max over the 32-bit range", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=1\nmax=2147483648\n", "bad-option-max"),
            ("a max that is not a number", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=1\nmax=ten\n", "bad-option-max"),
            ("a default above max", "type=int\ndefault=11\ntitle=t\nexposure=user\nmin=1\nmax=10\n", "bad-option-default"),
            ("a default below min", "type=int\ndefault=0\ntitle=t\nexposure=user\nmin=1\nmax=10\n", "bad-option-default"),
            ("a default that is not an int", "type=int\ndefault=1.5\ntitle=t\nexposure=user\nmin=1\nmax=10\n", "bad-option-default"),
            ("a default with a leading zero", "type=int\ndefault=05\ntitle=t\nexposure=user\nmin=1\nmax=10\n", "bad-option-default"),
            ("a min above max", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=9\nmax=3\n", "bad-option-max"),
            ("an int with no min", "type=int\ndefault=5\ntitle=t\nexposure=user\nmax=10\n", "missing-key"),
            ("a values key on an int", "type=int\ndefault=5\ntitle=t\nexposure=user\nmin=1\nmax=10\nvalues=a,b\n", "bad-option-key")):
        bad(label, opt(body), word)
    # enum options
    ok("an enum option", opt("type=enum\ndefault=b.c\ntitle=t\nexposure=user\nvalues=a,b.c,d_e-f\n"))
    ok("an enum of 17 values (no count limit)", opt("type=enum\ndefault=v1\ntitle=t\nexposure=user\nvalues=" + ",".join("v%d" % i for i in range(1, 18)) + "\n"))
    ok("an enum value of 33 bytes (no length limit)", opt("type=enum\ndefault=a\ntitle=t\nexposure=user\nvalues=a," + "b" * 33 + "\n"))
    ok("an enum of 16 values", opt("type=enum\ndefault=v1\ntitle=t\nexposure=user\nvalues=" + ",".join("v%d" % i for i in range(1, 17)) + "\n"))
    for label, body, word in (
            ("an enum of one value", "type=enum\ndefault=a\ntitle=t\nexposure=user\nvalues=a\n", "bad-option-values"),
            ("an enum with a repeated value", "type=enum\ndefault=a\ntitle=t\nexposure=user\nvalues=a,b,a\n", "bad-option-values"),
            ("an enum value in upper case", "type=enum\ndefault=a\ntitle=t\nexposure=user\nvalues=a,B\n", "bad-option-values"),
            ("an enum with an empty member", "type=enum\ndefault=a\ntitle=t\nexposure=user\nvalues=a,,b\n", "bad-option-values"),
            ("an enum default outside values", "type=enum\ndefault=c\ntitle=t\nexposure=user\nvalues=a,b\n", "bad-option-default"),
            ("an enum with no values", "type=enum\ndefault=a\ntitle=t\nexposure=user\n", "missing-key")):
        bad(label, opt(body), word)
    # text options
    ok("a text option", opt("type=text\ndefault=hello world\ntitle=t\nexposure=user\nmax_len=11\n"))
    ok("an empty text default within max_len (SDK-004 item 7)", opt("type=text\ndefault=\ntitle=t\nexposure=user\nmax_len=4\n"))
    ok("an empty text default at max_len 1", opt("type=text\ndefault=\ntitle=t\nexposure=hidden\nmax_len=1\n"))
    ok("a text option at max_len 512", opt("type=text\ndefault=x\ntitle=t\nexposure=user\nmax_len=512\n"))
    ok("a text option at max_len 513", opt("type=text\ndefault=x\ntitle=t\nexposure=user\nmax_len=513\n"))
    ok("a text option at max_len 4294967295", opt("type=text\ndefault=x\ntitle=t\nexposure=user\nmax_len=4294967295\n"))
    for label, body, word in (
            ("a max_len of 0", "type=text\ndefault=x\ntitle=t\nexposure=user\nmax_len=0\n", "bad-option-max-len"),
            ("a max_len of 4294967296", "type=text\ndefault=x\ntitle=t\nexposure=user\nmax_len=4294967296\n", "bad-option-max-len"),
            ("a max_len with a leading zero", "type=text\ndefault=x\ntitle=t\nexposure=user\nmax_len=08\n", "bad-option-max-len"),
            ("a default longer than max_len", "type=text\ndefault=hello\ntitle=t\nexposure=user\nmax_len=4\n", "bad-option-default"),
            ("a text with no default key", "type=text\ntitle=t\nexposure=user\nmax_len=4\n", "missing-key"),
            ("an empty default on a bool (no empty form)", "type=bool\ndefault=\ntitle=t\nexposure=user\n", "bad-option-default"),
            ("an empty default on an int (no empty form)", "type=int\ndefault=\ntitle=t\nexposure=user\nmin=1\nmax=10\n", "bad-option-default"),
            ("an empty default on an enum (no empty form)", "type=enum\ndefault=\ntitle=t\nexposure=user\nvalues=a,b\n", "bad-option-default"),
            ("an empty title (item 2 still refuses it)", "type=text\ndefault=x\ntitle=\nexposure=user\nmax_len=4\n", "bad-option-title"),
            ("a text with no max_len", "type=text\ndefault=x\ntitle=t\nexposure=user\n", "missing-key"),
            ("a min on a text option", "type=text\ndefault=x\ntitle=t\nexposure=user\nmax_len=4\nmin=1\n", "bad-option-key")):
        bad(label, opt(body), word)
    ok("a bool option", opt("type=bool\ndefault=false\ntitle=t\nexposure=hidden\n"))
    bad("a bool default of yes", opt("type=bool\ndefault=yes\ntitle=t\nexposure=user\n"), "bad-option-default")
    # a repeated [module] or [identity.x]: the keys the model keeps are the last header's, so its grammar faults are filed at that header, after
    # an earlier section's faults (the fault of the repeat itself is at the repeat too)
    module_part = base.split("\n[option.divider]")[0]
    second = module_part.replace("name=demo", "name=bad name")
    first("a repeated [module] whose second header has the bad name, after an earlier option's fault",
          module_part + "\n[option.a]\ntype=wat\n\n" + second.split("\n", 1)[1], "bad-option-type")
    first("a repeated [module] with the fault in the first header (a section is judged when it ends, before the repeat is met)", base.replace("name=demo", "name=bad name") + "\n" + module_part.split("\n", 1)[1], "bad-name")
    ident = "\n[identity.x]\nguid=8263f97a-31c1-4907-ba88-7df71fca058b\nage=1\nmod=\n"
    first("a repeated [identity.x] whose second header has the bad guid, after an earlier option's fault",
          base + ident + "\n[option.a]\ntype=wat\n" + ident.replace("8263f97a-31c1-4907-ba88-7df71fca058b", "zz"), "bad-option-type")
    # the order of faults within one section (SDK-004 item 4): the faults of the lines
    # first, in line order (a foreign key, a key of another type, a present key's own grammar), then a missing key (at the header), then min above
    # max, then a bad default; the same in every section, [module] and [identity.*] included
    first("an option's foreign key before a missing key (exposure absent, min on a bool)",
          opt("type=bool\ndefault=true\ntitle=t\nmin=1\n"), "bad-option-key")
    first("an option's own-grammar fault on a later line before a key of another type on an earlier line (judged as read)",
          opt("type=bool\ndefault=true\nmin=1\ntitle=\nexposure=user\n"), "bad-option-title")
    first("an option's invalid min before a missing key (exposure absent)",
          opt("type=int\ndefault=1\ntitle=t\nmin=x\nmax=5\n"), "bad-option-min")
    first("an option's bad title before a missing key (exposure absent)",
          opt("type=bool\ndefault=true\ntitle=\n"), "bad-option-title")
    first("an option's missing key before min above max (exposure absent)",
          opt("type=int\ndefault=1\ntitle=t\nmin=5\nmax=1\n"), "missing-key")
    first("an option's missing key before a bad default (exposure absent)",
          opt("type=bool\ndefault=yes\ntitle=t\n"), "missing-key")
    first("an option's min above max before a bad default",
          opt("type=int\ndefault=99\ntitle=t\nexposure=user\nmin=5\nmax=1\n"), "bad-option-max")
    first("an option's invalid max (a line fault) before a bad default",
          opt("type=int\ndefault=zz\ntitle=t\nexposure=user\nmin=1\nmax=x\n"), "bad-option-max")
    first("a module's bad name before its missing capabilities key",
          rep("capabilities=map-rows/1", "").replace("\nname=demo", "\nname=bad name", 1), "bad-name")
    first("a module's unknown key before its missing capabilities key",
          rep("capabilities=map-rows/1", "zz=1"), "unknown-key")
    first("an identity's bad guid before its missing age key",
          base + "\n[identity.x]\nguid=zz\nmod=\n", "bad-guid")
    # a key's own grammar is judged as the line is read, whatever the option's type (even a missing one), before the key is found to be another type's
    first("a bool option's malformed max (a key of another type, with a grammar fault of its own)",
          opt("type=bool\ndefault=true\ntitle=t\nexposure=user\nmax=x\n"), "bad-option-max")
    first("a type-less option's malformed min, before its missing type", opt("default=true\ntitle=t\nexposure=user\nmin=x\n"), "bad-option-min")
    first("a text option's one-member values", opt("type=text\ndefault=a\ntitle=t\nexposure=user\nmax_len=4\nvalues=a\n"), "bad-option-values")
    first("an int option's max_len of 0", opt("type=int\ndefault=0\ntitle=t\nexposure=user\nmin=0\nmax=1\nmax_len=0\n"), "bad-option-max-len")
    first("a well-formed key of another type is still bad-option-key", opt("type=bool\ndefault=true\ntitle=t\nexposure=user\nmax=3\n"), "bad-option-key")
    # the `inconsistent` rules in the reference reader's order: mod-adapter with an identity section (the `needs` line) comes before mod_scope=any
    # with one (the `mod_scope` line), whichever line is later
    ident_first = "[identity.x]\nguid=8263f97a-31c1-4907-ba88-7df71fca058b\nage=1\nmod=\n\n" + rep("needs=none", "needs=mod-adapter")
    want = "inconsistent: line %d:" % (ident_first.split("\n").index("needs=mod-adapter") + 1)
    f = faults(ident_first)
    RESULTS.append(("reader's first fault for mod-adapter and mod_scope=any beside an identity section names the needs line", bool(f) and f[0].startswith(want)))
    if not f or not f[0].startswith(want):
        print("FAIL inconsistent line: wanted %s, got %s" % (want, f))
    # arena_budget reads the [module] section that read_sidecar keeps, the last one of a repeated header (a key of an earlier one is not read)
    for label, text, want in (
            ("a repeated [module], the key in the first header only", "[module]\narena_budget_bytes=5\n\n[module]\nname=demo\n", 0),
            ("a repeated [module], the key in the last header only", "[module]\nname=demo\n\n[module]\narena_budget_bytes=7\n", 7),
            ("a repeated [module], the key in both headers", "[module]\narena_budget_bytes=5\n\n[module]\narena_budget_bytes=9\n", 9)):
        got = rd.arena_budget(text)
        kept = rd.read_sidecar(text, "demo")[0]["module"].get("arena_budget_bytes", "0")
        RESULTS.append(("arena_budget for " + label + " is " + str(want), got == (want, None) and int(kept) == want))
        if got != (want, None) or int(kept) != want:
            print("FAIL arena_budget for %s: wanted %d, got %r, read_sidecar keeps %r" % (label, want, got, kept))


def corpus_runner_cases(scratch):
    """The runner of the corpus, tests/tools/test_sidecar_corpus.py, is a gate of its own (a new disagreement fails it, so does a listed one
    that no longer occurs), and nothing else tests it. Run it over a scratch copy of the tree (the reader, the runner, the findings list and the
    corpus) with one fault at a time: the control passes; a bogus line added to the findings list is a STALE finding; and a reader that is made to disagree on a verdict, on a line number and on a record each fails the run, by the kind named. The
    corpus is the loader's and is not a kit file: in the kit-only tree it is absent and a SKIPPED line says so."""
    corpus = os.path.join(KIT, "tests", "fixtures", "sidecar-corpus")
    if not os.path.isdir(corpus):
        print("SKIPPED: the sidecar corpus is not in this tree (tests/fixtures/sidecar-corpus); the corpus runner is not exercised here")
        return
    runner_rel = os.path.join("tests", "tools", "test_sidecar_corpus.py")
    findings_rel = os.path.join("tests", "tools", "sidecar-corpus-findings.txt")
    reader_rel = os.path.join("tools", "check-sidecars.py")

    def tree(tag):
        top = os.path.join(scratch, "corpus-" + tag)    # a fresh directory per tag: nothing is reused
        for rel in (reader_rel, runner_rel, findings_rel):
            os.makedirs(os.path.dirname(os.path.join(top, rel)), exist_ok=True)
            shutil.copy(os.path.join(KIT, rel), os.path.join(top, rel))
        shutil.copytree(corpus, os.path.join(top, "tests", "fixtures", "sidecar-corpus"))
        return top

    def judge(label, top, rc_want, pattern):
        p = subprocess.run([sys.executable, "-I", "-B", os.path.join(top, runner_rel), "--require"], capture_output=True, text=True)
        out = p.stdout + p.stderr
        ok = p.returncode == rc_want and re.search(pattern, out) is not None
        RESULTS.append(("corpus runner: " + label, ok))
        if not ok:
            print("FAIL corpus runner %s: exit %d, wanted %d and /%s/\n%s" % (label, p.returncode, rc_want, pattern, out))

    judge("the control passes: the reader agrees with every case and no finding is listed", tree("control"), 0, r" 0 disagreements \(all listed: yes\)")

    top = tree("stale")
    path = os.path.join(top, findings_rel)
    write(path, read(path).rstrip("\n") + "\nno-such-case\tverdict\tok\treject bad-name\towner\n")
    judge("a listed finding that does not occur is STALE (exit 1)", top, 1, r"FAIL STALE finding")

    for n, (label, old, new, pattern) in enumerate((
            ("a reader that accepts a bad arena budget disagrees on the verdict", 'if "arena_budget_bytes" in m and not', 'if False and not',
             r"NEW disagreement.*\| verdict \|"),
            ("a reader that names the wrong line for a missing key disagrees on the line", '_fault("missing-key", hline, "[module] lacks',
             '_fault("missing-key", 0, "[module] lacks', r"NEW disagreement.*\| line \|"),
            ("a reader that keeps another age for an identity disagrees on the records", 'model["identities"][header[len("identity."):]] = flat',
             'model["identities"][header[len("identity."):]] = dict(flat, age="0")', r"NEW disagreement.*\| records \|"))):
        top = tree("reader%d" % n)
        text = read(os.path.join(top, reader_rel))
        if old not in text:
            RESULTS.append(("corpus runner: plant text present: " + label, False))
            print("FAIL corpus runner plant text %r not in the reader" % old)
            continue
        write(os.path.join(top, reader_rel), text.replace(old, new, 1))
        judge(label, top, 1, pattern)


def main(argv):
    if argv:
        print("usage: test_check_sidecars.py", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="check-sidecars-test-") as scratch:
        scratch = os.path.join(scratch, "w")
        sc = lambda root, n: os.path.join(root, SIDECARS[n])                  # noqa: E731
        dc = lambda desc, n: os.path.join(desc, n + ".describe")              # noqa: E731
        cfg = lambda root, n: os.path.join(root, os.path.dirname(SIDECARS[n]), n + ".ini")   # noqa: E731

        # the control: the synthetic tree passes
        root, desc = fresh(scratch)
        rc, out = run(root, desc)
        RESULTS.append(("the unmodified tree passes", rc == 0 and "3 sidecar(s) agree" in out))
        if rc != 0:
            print("FAIL control: exit %d\n%s" % (rc, out))

        # the sidecar disagrees with the descriptor, one field at a time (the descriptor is a module host's read-back)
        case(scratch, "a wrong version", lambda r, d: edit(sc(r, "demo"), "version=0.1.0", "version=0.1.1"), r"demo: version is '0\.1\.1'")
        case(scratch, "a version that differs only in build metadata", lambda r, d: edit(sc(r, "demo"), "version=0.1.0", "version=0.1.0+x"), r"demo: version")
        case(scratch, "a wrong abi_required", lambda r, d: edit(sc(r, "demo"), "\nabi_required=1.0\n", "\nabi_required=1.1\n"), r"demo: abi_required")
        case(scratch, "abi_required 1.1 in sidecar and descriptor alike for a module that does not call mod_folder (the rule is 1.0)",
             lambda r, d: (edit(sc(r, "demo"), "\nabi_required=1.0\n", "\nabi_required=1.1\n"), edit(dc(d, "demo"), "abi_required=1.0", "abi_required=1.1")),
             r"demo: abi_required is '1\.1', the module does not call the host's mod_folder, so it requires 1\.0")
        case(scratch, "abi_required 1.0 in sidecar and descriptor alike for a module that calls the map watch (the rule is 1.3)",
             lambda r, d: (edit(sc(r, "adapt"), "\nabi_required=1.3\n", "\nabi_required=1.0\n"), edit(dc(d, "adapt"), "abi_required=1.3", "abi_required=1.0")),
             r"adapt: abi_required is '1\.0', the module calls the host's map watch, so it requires 1\.3 \(ABI 1\.3 appended it\)")
        dm = lambda r: os.path.join(r, "modules/demo/module.cpp")                # noqa: E731
        app = lambda r, t: write(dm(r), read(dm(r)) + t)                         # noqa: E731
        case_passes(scratch, "map_watch and map_state named only in comments do not raise the ABI",
                    lambda r, d: app(r, "\n// map_watch(); map_state(x);\n/* a block comment\n   that says map_state and map_watch // too */\n"))
        case_passes(scratch, "map_watch named only in string literals (and a // inside one) does not raise the ABI",
                    lambda r, d: app(r, '\nstatic const char* const kNote = "map_state // is not a call"; static const char kQ[] = "\\"map_watch\\"";\n'))
        case(scratch, "a real map_state call in code raises the ABI to 1.3, even with a comment on the line",
             lambda r, d: app(r, "\nstatic void probe(const void* h) { map_state(h); }  // a comment after it\n"),
             r"demo: abi_required is '1\.0', the module calls the host's map watch, so it requires 1\.3")
        both = lambda abi: lambda r, d: (edit(sc(r, "demo"), "\nneeds=none\n", "\nneeds=after-code-ready\n"),   # noqa: E731
                                         edit(sc(r, "demo"), "\nabi_required=1.0\n", "\nabi_required=%s\n" % abi),
                                         edit(dc(d, "demo"), "needs=none", "needs=after-code-ready"),
                                         edit(dc(d, "demo"), "abi_required=1.0", "abi_required=%s" % abi),
                                         app(r, "\nstatic void probe(const void* h) { map_state(h); }\n"))
        case(scratch, "a module that needs after-code-ready (1.2) and calls the map watch (1.3) requires 1.3, the higher rule wins",
             both("1.2"), r"demo: abi_required is '1\.2', the module calls the host's map watch, so it requires 1\.3")
        case_passes(scratch, "after-code-ready and the map watch together, at abi_required 1.3", both("1.3"))
        case(scratch, "a module that calls mod_folder requires 1.1", lambda r, d: app(r, "\nvoid f(const void* h) { mod_gate(h, 0); }\n"),
             r"demo: abi_required is '1\.0', the module calls the host's mod_folder, so it requires 1\.1")
        abi_step_cases(scratch)
        case(scratch, "mods that differs from the module's kMods list", lambda r, d: edit(sc(r, "adapt"), "mods=base", "mods=base,other"),
             r"adapt: mods is 'base,other' in the sidecar, the module's kMods lists 'base'")
        case_passes(scratch, "a mod name that differs only in case is the same mod", lambda r, d: edit(sc(r, "adapt"), "mods=base", "mods=Base"))
        case(scratch, "a module that stands down on other mods and a sidecar with mods=any", lambda r, d: edit(sc(r, "adapt"), "mods=base", "mods=any"),
             r"adapt: the module stands down on a mod it does not suit")
        case(scratch, "a sidecar that restricts mods for a module with no mod_gate", lambda r, d: edit(sc(r, "demo"), "\ncapabilities=map-rows/1\n", "\ncapabilities=map-rows/1\nmods=base\n"),
             r"demo: mods is 'base' in the sidecar and the module has no mod_gate")
        case(scratch, "a module whose mod_gate call is gone but whose sidecar still restricts mods", lambda r, d: edit(os.path.join(r, "adapters/adapt/module.cpp"), "mod_gate(", "mod_gate_removed("),
             r"adapt: mods is 'base' in the sidecar and the module has no mod_gate")
        case(scratch, "a wrong target_kind", lambda r, d: edit(sc(r, "demo"), "target_kind=exe", "target_kind=mod-dll"), r"demo: target_kind")
        case(scratch, "a wrong effect", lambda r, d: edit(sc(r, "demo"), "effect=presentation", "effect=gamestate"), r"demo: effect")
        case(scratch, "a wrong state", lambda r, d: edit(sc(r, "demo"), "state=derived", "state=none"), r"demo: state")
        case(scratch, "a wrong needs list", lambda r, d: edit(sc(r, "adapt"), "needs=gamedll-ready,session-gate,mod-adapter", "needs=gamedll-ready,mod-adapter"), r"adapt: needs")
        case(scratch, "a wrong mod_scope", lambda r, d: edit(sc(r, "adapt"), "mod_scope=any", "mod_scope=identities"), r"adapt: mod_scope")
        case(scratch, "a wrong mod_scope the other way", lambda r, d: edit(sc(r, "pinned"), "mod_scope=identities", "mod_scope=any"), r"pinned: mod_scope")
        case(scratch, "a wrong name", lambda r, d: edit(sc(r, "demo"), "name=demo", "name=demo2"), r"demo: name")
        # the descriptor changes while the sidecar stays (what a changed module source gives)
        case(scratch, "a descriptor version that the sidecar lacks", lambda r, d: edit(dc(d, "demo"), "version=0.1.0", "version=0.2.0"),
             r"demo: version is '0\.1\.0' in the sidecar, the descriptor says '0\.2\.0'")
        case(scratch, "a descriptor that needs more", lambda r, d: edit(dc(d, "adapt"), "needs=gamedll-ready,session-gate,mod-adapter", "needs=gamedll-ready,python-ready,session-gate,mod-adapter"), r"adapt: needs")
        case(scratch, "a descriptor without the mod-adapter bit", lambda r, d: edit(dc(d, "adapt"), "needs=gamedll-ready,session-gate,mod-adapter", "needs=gamedll-ready,session-gate"), r"adapt: needs")
        case(scratch, "needs words out of bit order", lambda r, d: edit(sc(r, "adapt"), "needs=gamedll-ready,session-gate,mod-adapter", "needs=mod-adapter,gamedll-ready,session-gate"), r"adapt: sidecar bad-needs")
        case(scratch, "an unknown needs word", lambda r, d: edit(sc(r, "adapt"), "mod-adapter", "mod-adapters"), r"adapt: sidecar bad-needs")
        case(scratch, "mod-adapter with an identity section",
             lambda r, d: write(sc(r, "adapt"), read(sc(r, "adapt")) + "\n[identity.a]\nguid=54aca6cd-5547-4bd9-b332-2c9c23d82eec\nage=1\nmod=Somemod\n"),
             r"adapt: sidecar inconsistent: line \d+: (needs holds mod-adapter, which excludes|mod_scope=any with 1 identity)")
        case(scratch, "after-code-ready beside mod-adapter", lambda r, d: edit(sc(r, "adapt"), "session-gate,mod-adapter", "session-gate,mod-adapter,after-code-ready"),
             r"adapt: sidecar inconsistent: line \d+: needs holds after-code-ready, which excludes mod-adapter")
        case(scratch, "after-code-ready with abi_required 1.0", lambda r, d: edit(sc(r, "demo"), "\nneeds=none\n", "\nneeds=after-code-ready\n"),
             r"demo: sidecar inconsistent: line \d+: needs holds after-code-ready, which needs abi_required 1\.2")
        case(scratch, "after-code-ready in sidecar and descriptor alike at abi 1.0 (the rule is 1.2)",
             lambda r, d: (edit(sc(r, "demo"), "\nneeds=none\n", "\nneeds=after-code-ready\n"), edit(dc(d, "demo"), "needs=none", "needs=after-code-ready")),
             r"demo: abi_required is '1\.0', the module needs after-code-ready, so it requires 1\.2 \(ABI 1\.2 appended it\)")
        case(scratch, "mods with a duplicate", lambda r, d: edit(sc(r, "adapt"), "mods=base", "mods=base,base"), r"adapt: sidecar bad-mods")
        case(scratch, "an empty mods", lambda r, d: edit(sc(r, "adapt"), "mods=base", "mods="), r"adapt: sidecar bad-mods")
        case(scratch, "a bad requires", lambda r, d: edit(sc(r, "demo"), "format=1", "format=1\nrequires=b,a"), r"demo: sidecar bad-requires")
        # identities, in both directions
        case(scratch, "a missing identity section", lambda r, d: edit(sc(r, "pinned"), "[identity.two]\nguid=54aca6cd-5547-4bd9-b332-2c9c23d82eec\nage=2\nmod=Somemod\n", ""),
             r"pinned: the descriptor's identity 54aca6cd-5547-4bd9-b332-2c9c23d82eec:2 has no")
        case(scratch, "an identity the descriptor lacks", lambda r, d: edit(dc(d, "pinned"), "identity=54aca6cd-5547-4bd9-b332-2c9c23d82eec:2\n", ""),
             r"pinned: the sidecar's identity 54aca6cd-5547-4bd9-b332-2c9c23d82eec:2 is not in the descriptor")
        case(scratch, "an identity with no mod key", lambda r, d: edit(sc(r, "pinned"), "age=1\nmod=\n", "age=1\n"), r"pinned: sidecar missing-key: .*\[identity\.one\] lacks mod")
        case(scratch, "a malformed non-empty mod", lambda r, d: edit(sc(r, "pinned"), "mod=Somemod", "mod=Some?mod"), r"pinned: sidecar bad-mod")
        case(scratch, "an empty guid is refused", lambda r, d: edit(sc(r, "pinned"), "guid=8263f97a-31c1-4907-ba88-7df71fca058b", "guid="), r"pinned: sidecar bad-guid")
        case(scratch, "a wrong guid", lambda r, d: edit(sc(r, "pinned"), "guid=8263f97a", "guid=8263f97b"), r"pinned: .*identity")
        case(scratch, "a wrong age", lambda r, d: edit(sc(r, "pinned"), "age=2", "age=3"), r"pinned: .*identity")
        case(scratch, "two identity sections naming one identity", lambda r, d: write(sc(r, "pinned"), read(sc(r, "pinned")) + "\n[identity.three]\nguid=54aca6cd-5547-4bd9-b332-2c9c23d82eec\nage=2\nmod=Somemod\n"),
             r"pinned: .*(two \[identity|identity)")
        # builds
        case(scratch, "a wrong exe build label", lambda r, d: edit(sc(r, "demo"), "bb-2", "bb-3"), r"demo: exe_builds")
        case(scratch, "a missing exe build label", lambda r, d: edit(sc(r, "demo"), "exe_builds=aa-1,bb-2", "exe_builds=aa-1"), r"demo: exe_builds")
        case(scratch, "exe_builds=any for a module with an exe image set", lambda r, d: edit(sc(r, "demo"), "exe_builds=aa-1,bb-2", "exe_builds=any"), r"demo: exe_builds")
        case(scratch, "an exe image set for a module that names none", lambda r, d: edit(sc(r, "pinned"), "exe_builds=any", "exe_builds=aa-1,bb-2"), r"pinned: exe_builds")
        case(scratch, "--images-dir names another folder", lambda r, d: None, r"demo: exe_builds is 'aa-1,bb-2', the module's signature-image set \(exe\) gives ''", ("--images-dir", "elsewhere"))
        # default section against the options
        case(scratch, "an undeclared key in the default section", lambda r, d: edit(cfg(r, "demo"), "divider=true", "divider=true\nundeclared=1"), r"demo: the default section's key undeclared is not a declared option")
        case(scratch, "a changed default", lambda r, d: edit(cfg(r, "demo"), "divider=true", "divider=false"), r"demo: option divider: default is 'true' in the sidecar, 'false'")
        case(scratch, "a user option missing from the default section", lambda r, d: edit(cfg(r, "demo"), "divider=true\n", ""), r"demo: option divider .* does not appear")
        case(scratch, "an order key in the default section", lambda r, d: edit(cfg(r, "demo"), "divider=true", "divider=true\norder=5"), r"demo: the default section sets order")
        case(scratch, "a default section that is missing", lambda r, d: edit(cfg(r, "demo"), "[demo]", "[other]"), r"demo: .* has no \[demo\] section")
        case_passes(scratch, "a hidden option may be left out of the default section", lambda r, d: None)
        # the reader's rules
        case(scratch, "an unparseable sidecar", lambda r, d: write(sc(r, "demo"), "[module]\nthis is not an ini line\n"), r"demo: sidecar syntax-error")
        case(scratch, "an unknown key", lambda r, d: edit(sc(r, "demo"), "format=1", "format=1\nbogus=1"), r"demo: sidecar unknown-key")
        case(scratch, "a missing required key", lambda r, d: edit(sc(r, "demo"), "title=Demo module\n", ""), r"demo: sidecar missing-key")
        case(scratch, "a non-SemVer version", lambda r, d: edit(sc(r, "demo"), "version=0.1.0", "version=1.0"), r"demo: sidecar bad-version")
        case(scratch, "format 3", lambda r, d: edit(sc(r, "demo"), "format=1", "format=3"), r"demo: sidecar unsupported-format")
        # confirmed_builds (format 2): the producer's check compares the sidecar's list with the module's own table, in
        # <describe-dir>/<name>.confirmed_builds. The synthetic module is exe-only, so it becomes a mod-DLL module here.
        build_a = "0123abcd-4567-89ab-cdef-0123456789ab-1"
        build_b = "0123abcd-4567-89ab-cdef-0123456789ac-2"

        def listed(r, d, value, table):
            edit(sc(r, "demo"), "format=1", "format=2")
            edit(sc(r, "demo"), "target_kind=exe", "target_kind=mod-dll")
            edit(dc(d, "demo"), "target_kind=exe", "target_kind=mod-dll")
            if value is not None:
                edit(sc(r, "demo"), "\ncapabilities=map-rows/1\n", "\ncapabilities=map-rows/1\nconfirmed_builds=%s\n" % value)
            if table is not None:
                write(os.path.join(d, "demo.confirmed_builds"), "".join(b + "\n" for b in table))

        case_passes(scratch, "a format-2 module without the key and without a table", lambda r, d: listed(r, d, None, None))
        case_passes(scratch, "confirmed_builds equal to the module's table", lambda r, d: listed(r, d, build_a + "," + build_b, [build_b, build_a]))
        case_passes(scratch, "confirmed_builds=none with an empty table", lambda r, d: listed(r, d, "none", []))
        case(scratch, "confirmed_builds with no table to prove it", lambda r, d: listed(r, d, build_a, None), r"demo: confirmed_builds is .* there is no")
        case(scratch, "a build the module's table lacks", lambda r, d: listed(r, d, build_a + "," + build_b, [build_a]), r"demo: confirmed_builds is .* the module's table")
        case(scratch, "a build the sidecar lacks", lambda r, d: listed(r, d, build_a, [build_a, build_b]), r"demo: confirmed_builds is .* the module's table")
        def unreadable(r, d, as_folder):
            listed(r, d, build_a, None)
            proof = os.path.join(d, "demo.confirmed_builds")
            if as_folder:
                os.makedirs(proof)
            else:
                with open(proof, "wb") as f:
                    f.write(b"\xff\n")

        case(scratch, "a table that is not ASCII", lambda r, d: unreadable(r, d, False), r"demo: cannot read the module's table of confirmed builds")
        case(scratch, "a table that cannot be read", lambda r, d: unreadable(r, d, True), r"demo: cannot read the module's table of confirmed builds")
        case(scratch, "a table for a sidecar without the key", lambda r, d: listed(r, d, None, [build_a]), r"demo: .* the sidecar has no confirmed_builds")
        case(scratch, "a malformed list", lambda r, d: listed(r, d, build_a + "," + build_a, [build_a]), r"demo: sidecar bad-confirmed-builds")
        case(scratch, "an option named for a loader key", lambda r, d: edit(sc(r, "demo"), "[option.divider]", "[option.order]"), r"demo: sidecar reserved-option")
        case(scratch, "capabilities back to none for a module that announces one", lambda r, d: edit(sc(r, "demo"), "\ncapabilities=map-rows/1\n", "\ncapabilities=none\n"),
             r"demo: capabilities is 'none' in the sidecar, the module announces 'map-rows/1'")
        case(scratch, "a capability the module does not announce", lambda r, d: edit(sc(r, "demo"), "capabilities=map-rows/1", "capabilities=map-rows/1,other/1"), r"demo: capabilities is")
        case(scratch, "an announced capability the sidecar lacks (the source changes)", lambda r, d: edit(dm(r), '"map-rows/1"', '"map-rows/2"'),
             r"demo: capabilities is 'map-rows/1' in the sidecar, the module announces 'map-rows/2'")
        case(scratch, "an announcement in a module's core/ subdirectory",
             lambda r, d: write(os.path.join(r, "modules/demo/core/extra.cpp"), 'void f(const CivmlHostApi* api, void* self) { api->capability_set(self, "extra/1", 0, 0); }\n'),
             r"demo: capabilities is 'map-rows/1' in the sidecar, the module announces 'extra/1,map-rows/1'")
        case(scratch, "a capability_set call the scan cannot read",
             lambda r, d: write(os.path.join(r, "modules/demo/core/extra.cpp"), 'void f(const CivmlHostApi* api, Shell* s) { api->capability_set(s->self(), "extra/1", 0, 0); }\n'),
             r"demo: 2 capability_set call\(s\) in the sources, 1 of a form this scan reads")
        case(scratch, "a byte outside ASCII", lambda r, d: edit(sc(r, "demo"), "Demo module", "Demo module\xe9"), r"demo: .*(bad-encoding|cannot read)")
        case(scratch, "a sidecar named for another module", lambda r, d: edit(sc(r, "demo"), "file=demo.dll", "file=other.dll"), r"demo: sidecar file-mismatch: line \d+: file is 'other\.dll'")
        # the manifest: a DLL with no sidecar line, a sidecar line with no DLL, a missing config line, a sidecar staged away from its DLL
        manifest = lambda r: os.path.join(r, "tools", "stage-manifest.txt")                      # noqa: E731
        drop = lambda r, prefix: write(manifest(r), "".join(l + "\n" for l in read(manifest(r)).splitlines() if not l.startswith(prefix)))   # noqa: E731
        case(scratch, "a staged DLL with no sidecar line", lambda r, d: drop(r, "sidecar modules/demo"), r"demo: the manifest stages civ4ml/modules/demo\.dll and no `sidecar` line")
        case(scratch, "a sidecar line whose stem is not a staged DLL's", lambda r, d: drop(r, "file build/adapt"), r"adapt: a `sidecar` line whose stem is not a staged DLL")
        case(scratch, "a missing config line", lambda r, d: drop(r, "config modules/demo"), r"demo: the manifest has no config line")
        case(scratch, "a sidecar staged away from its DLL", lambda r, d: edit(manifest(r), "civ4ml/modules/demo.module.ini", "civ4ml/demo.module.ini"), r"demo: the sidecar is staged at civ4ml/demo\.module\.ini")
        root, desc = fresh(scratch)
        write(manifest(root), read(manifest(root)) + "bogus line\n")
        rc, out = run(root, desc)
        RESULTS.append(("a malformed manifest line is a usage error (exit 2)", rc == 2 and "expected `file|config|sidecar SOURCE DEST`" in out))
        case(scratch, "no descriptor for a module", lambda r, d: os.remove(dc(d, "demo")), r"demo: no descriptor to compare with")
        # --dest-dir: the stage folder is an argument, not the engine's civ4ml/modules
        root, desc = fresh(scratch)
        write(manifest(root), read(manifest(root)).replace("civ4ml/modules/", "pkg/mods/"))
        rc, out = run(root, desc, ("--dest-dir", "pkg/mods"))
        RESULTS.append(("--dest-dir names another stage folder", rc == 0))
        rc, out = run(root, desc)
        RESULTS.append(("the default stage folder refuses a manifest that stages elsewhere", rc == 1 and "the sidecar is staged at pkg/mods/demo.module.ini" in out))

        # a staged tree: the staged sidecar must be byte-identical to its source and beside its DLL
        root, desc = fresh(scratch)
        stage = os.path.join(scratch, "stage")
        for n, src in SIDECARS.items():
            write(os.path.join(stage, "civ4ml", "modules", n + ".module.ini"), read(os.path.join(root, src)))
            write(os.path.join(stage, "civ4ml", "modules", n + ".dll"), "x")
        rc, out = run(root, desc, ("--stage", stage))
        RESULTS.append(("a staged tree whose sidecars equal their sources passes", rc == 0 and "staged copies match" in out))
        write(os.path.join(stage, "civ4ml", "modules", "demo.module.ini"), read(os.path.join(root, SIDECARS["demo"])) + "# changed\n")
        rc, out = run(root, desc, ("--stage", stage))
        RESULTS.append(("a staged sidecar that differs from its source fails", rc == 1 and "the staged civ4ml/modules/demo.module.ini differs" in out))
        os.remove(os.path.join(stage, "civ4ml", "modules", "demo.module.ini"))
        rc, out = run(root, desc, ("--stage", stage))
        RESULTS.append(("a staged DLL with no staged sidecar fails", rc == 1 and "the stage lacks civ4ml/modules/demo.module.ini" in out))
        write(os.path.join(stage, "civ4ml", "modules", "demo.module.ini"), read(os.path.join(root, SIDECARS["demo"])))
        os.remove(os.path.join(stage, "civ4ml", "modules", "demo.dll"))
        rc, out = run(root, desc, ("--stage", stage))
        RESULTS.append(("a staged sidecar with no staged DLL fails", rc == 1 and "a sidecar and no DLL" in out))

        # usage: a missing manifest is exit 2
        p = subprocess.run([sys.executable, "-I", "-B", CHECK, "--manifest", os.path.join(scratch, "nope.txt"), "--describe-dir", desc], capture_output=True, text=True)
        RESULTS.append(("a missing manifest is a usage error (exit 2)", p.returncode == 2))

        reader_cases()
        corpus_runner_cases(scratch)

    bad = [label for label, ok in RESULTS if not ok]
    print("test_check_sidecars: %d case(s), %d failed%s" % (len(RESULTS), len(bad), "".join("\n  FAILED: " + b for b in bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
