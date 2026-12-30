#!/usr/bin/env python3
"""tests/tools/test_check_imports.py

Purpose: prove tools/check-imports.py rejects what it claims to reject, using small
         synthetic PE32 files built here (no compiler, no game or mod bytes): a
         clean DLL, an unlisted import, a delay-load import, an import by ordinal,
         the wrong machine, a file that is not a DLL, a constructor/CRT/TLS section
         and a TLS directory. Every rejection must exit 1 (a crash or a usage
         error exiting 2 cannot pass for a rejection).
Authors: Matt Modene (@mattmodene)

Run: python3 -I -B tests/tools/test_check_imports.py   (from the repository root)
"""

import importlib.util
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("check_imports", os.path.join(HERE, "..", "..", "tools", "check-imports.py"))
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)

FAILURES = 0


def check(cond, what):
    global FAILURES
    if not cond:
        FAILURES += 1
        print("FAIL  " + what)
    else:
        print("ok    " + what)


def build_pe(imports=(), delay=(), machine=0x014C, dll=True, extra_sections=(), tls=False):
    """imports/delay: list of (dll_name, [function name or integer ordinal])."""
    va = 0x1000
    raw = 0x400
    data = bytearray()   # section content, addressed at va + offset

    def put_str(text, hint=True):
        off = len(data)
        data.extend((b"\0\0" if hint else b"") + text.encode("ascii") + b"\0")
        if len(data) % 2:
            data.append(0)
        return va + off

    def thunks(names):
        entries = []
        for n in names:
            entries.append(0x80000000 | n if isinstance(n, int) else put_str(n))
        off = len(data)
        for e in entries:
            data.extend(struct.pack("<I", e))
        data.extend(struct.pack("<I", 0))
        return va + off

    descriptors = []
    for dll_name, names in imports:
        name_rva = put_str(dll_name, hint=False)
        int_rva = thunks(names)
        descriptors.append((int_rva, name_rva))
    delay_descriptors = []
    for dll_name, names in delay:
        name_rva = put_str(dll_name, hint=False)
        int_rva = thunks(names)
        delay_descriptors.append((name_rva, int_rva))
    import_rva = va + len(data)
    for int_rva, name_rva in descriptors:
        data.extend(struct.pack("<5I", int_rva, 0, 0, name_rva, int_rva))
    data.extend(b"\0" * 20)
    delay_rva = va + len(data)
    for name_rva, int_rva in delay_descriptors:
        data.extend(struct.pack("<8I", 1, name_rva, 0, int_rva, int_rva, 0, 0, 0))
    data.extend(b"\0" * 32)
    tls_rva = va + len(data)
    data.extend(b"\0" * 24)

    names = [".idata"] + list(extra_sections)
    nsec = len(names)
    opt_size = 224
    pe_off = 0x80
    headers = bytearray(raw)
    headers[0:2] = b"MZ"
    struct.pack_into("<I", headers, 0x3C, pe_off)
    headers[pe_off:pe_off + 4] = b"PE\0\0"
    characteristics = 0x2102 if dll else 0x0102
    struct.pack_into("<HHIIIHH", headers, pe_off + 4, machine, nsec, 0, 0, 0, opt_size, characteristics)
    opt = pe_off + 24
    struct.pack_into("<H", headers, opt, 0x010B)
    struct.pack_into("<I", headers, opt + 92, 16)
    dirs = opt + 96
    if imports:
        struct.pack_into("<II", headers, dirs + 8 * ci.DIR_IMPORT, import_rva, 20 * (len(imports) + 1))
    if delay:
        struct.pack_into("<II", headers, dirs + 8 * ci.DIR_DELAY_IMPORT, delay_rva, 32 * (len(delay) + 1))
    if tls:
        struct.pack_into("<II", headers, dirs + 8 * ci.DIR_TLS, tls_rva, 24)
    sec = opt + opt_size
    for i, name in enumerate(names):
        base = sec + 40 * i
        headers[base:base + 8] = name.encode("ascii").ljust(8, b"\0")
        if i == 0:
            struct.pack_into("<IIII", headers, base + 8, len(data), va, len(data), raw)
        else:
            struct.pack_into("<IIII", headers, base + 8, 0, va + 0x1000 * i, 0, 0)
    return bytes(headers) + bytes(data)


def run(blob, allow_text, scratch, tag):
    path = os.path.join(scratch, tag + ".dll")
    with open(path, "wb") as fh:
        fh.write(blob)
    allow = os.path.join(scratch, tag + ".allow")
    with open(allow, "w", encoding="ascii") as fh:
        fh.write(allow_text)
    out_path = os.path.join(scratch, tag + ".out")
    with open(out_path, "w", encoding="utf-8") as out:
        saved = sys.stdout
        sys.stdout = out
        try:
            rc = ci.main(["--allow", allow, path])
        finally:
            sys.stdout = saved
    with open(out_path, "r", encoding="utf-8") as fh:
        return rc, fh.read()


def main():
    allow = "kernel32.dll GetLastError\nkernel32.dll CloseHandle\n"
    scratch_root = os.path.join(os.environ.get("CIVML_BUILD") or os.path.join(HERE, "..", "..", "build"), "test-tmp")   # under this run's build directory
    os.makedirs(scratch_root, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_root) as d:
        rc, out = run(build_pe(imports=[("kernel32.dll", ["GetLastError", "CloseHandle"])]), allow, d, "good")
        check(rc == 0 and "OK" in out, "a clean DLL with listed imports is accepted")
        rc, out = run(build_pe(), allow, d, "none")
        check(rc == 0, "a DLL with no imports is accepted")

        rc, out = run(build_pe(imports=[("kernel32.dll", ["GetTickCount"])]), allow, d, "unlisted")
        check(rc == 1 and "kernel32.dll!GetTickCount" in out, "an unlisted kernel32 import is rejected (exit 1)")
        rc, out = run(build_pe(imports=[("api-ms-win-crt-runtime-l1-1-0.dll", ["_exit"])]), allow, d, "ucrt")
        check(rc == 1 and "api-ms-win-crt-" in out, "a UCRT import is rejected")
        rc, out = run(build_pe(delay=[("kernel32.dll", ["GetTickCount"])]), allow, d, "delay")
        check(rc == 1 and "delay-load" in out, "a delay-load import not on the list is rejected")
        rc, out = run(build_pe(delay=[("kernel32.dll", ["GetLastError"])]), allow, d, "delay-ok")
        check(rc == 0, "a listed delay-load import is accepted")
        rc, out = run(build_pe(imports=[("kernel32.dll", [17])]), allow, d, "ordinal")
        check(rc == 1 and "#17" in out, "an import by ordinal is rejected even from a listed DLL")
        rc, out = run(build_pe(machine=0x8664), allow, d, "machine")
        check(rc == 1 and "not i386" in out, "the wrong machine is rejected")
        rc, out = run(build_pe(dll=False), allow, d, "exe")
        check(rc == 1 and "not marked as a DLL" in out, "a file that is not a DLL is rejected")
        for sec in (".ctors", ".CRT", ".tls", ".dtors"):
            rc, out = run(build_pe(extra_sections=[sec]), allow, d, "sec" + sec.strip("."))
            check(rc == 1 and ("section " + sec) in out, "a %s section is rejected" % sec)
        rc, out = run(build_pe(extra_sections=[".text", ".rdata", ".data", ".reloc", ".buildid"]), allow, d, "secok")
        check(rc == 0, "the ordinary section names are accepted")
        rc, out = run(build_pe(tls=True), allow, d, "tlsdir")
        check(rc == 1 and "TLS directory" in out, "a TLS directory is rejected")

        junk = os.path.join(d, "junk.dll")
        with open(junk, "wb") as fh:
            fh.write(b"not a pe file at all")
        allow_path = os.path.join(d, "a.allow")
        with open(allow_path, "w", encoding="ascii") as fh:
            fh.write(allow)
        check(ci.main(["--allow", allow_path, junk]) == 2, "a file that is not a PE exits 2, not 0 or 1")

    print("%d failure(s)" % FAILURES)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
