"""tools/pereader.py

Purpose: the one reader of a 32-bit PE file's headers and tables for the gate tools
         (check-imports.py, check-no-spike.py). Pure stdlib, data only: it parses the
         headers, the import, delay-import and export tables, and never touches code bytes.
Authors: Matt Modene (@mattmodene)

A tool imports it by path (`python3 -I` puts no script directory on sys.path):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from pereader import Pe, PeError
"""

import struct

MACHINE_I386 = 0x014C
PE32_MAGIC = 0x010B
CHAR_DLL = 0x2000
DIR_EXPORT = 0
DIR_IMPORT = 1
DIR_TLS = 9
DIR_DELAY_IMPORT = 13
SCN_MEM_DISCARDABLE = 0x02000000
SCN_MEM_EXECUTE = 0x20000000
SCN_MEM_WRITE = 0x80000000


class PeError(Exception):
    pass


def _u16(data, off):
    if off < 0 or off + 2 > len(data):
        raise PeError("read past end of file at 0x%x" % off)
    return struct.unpack_from("<H", data, off)[0]


def _u32(data, off):
    if off < 0 or off + 4 > len(data):
        raise PeError("read past end of file at 0x%x" % off)
    return struct.unpack_from("<I", data, off)[0]


def _cstr(data, off):
    if off < 0 or off >= len(data):
        raise PeError("string offset 0x%x outside file" % off)
    end = data.find(b"\0", off)
    if end < 0 or end - off > 512:
        raise PeError("unterminated or oversized string at 0x%x" % off)
    return data[off:end].decode("ascii", "replace")


class Pe:
    def __init__(self, data):
        self.data = data
        if data[:2] != b"MZ":
            raise PeError("not a PE file (no MZ header)")
        pe = _u32(data, 0x3C)
        if data[pe:pe + 4] != b"PE\0\0":
            raise PeError("not a PE file (no PE signature)")
        coff = pe + 4
        self.machine = _u16(data, coff)
        nsec = _u16(data, coff + 2)
        optsize = _u16(data, coff + 16)
        self.characteristics = _u16(data, coff + 18)
        opt = coff + 20
        self.magic = _u16(data, opt)
        if self.magic != PE32_MAGIC:
            raise PeError("not a PE32 image (optional header magic 0x%x)" % self.magic)
        ndirs = _u32(data, opt + 92)
        self.dirs = []
        for i in range(min(ndirs, 16)):
            self.dirs.append((_u32(data, opt + 96 + 8 * i), _u32(data, opt + 100 + 8 * i)))
        self.sections = []
        self.section_names = []
        self.section_info = []   # (name, virtual size, raw size, characteristics), as the section table states them
        sec = opt + optsize
        for i in range(nsec):
            base = sec + 40 * i
            if base + 40 > len(data):
                raise PeError("truncated section table")
            self.section_names.append(data[base:base + 8].split(b"\0", 1)[0].decode("ascii", "replace"))
            vsize = _u32(data, base + 8)
            va = _u32(data, base + 12)
            rawsize = _u32(data, base + 16)
            rawptr = _u32(data, base + 20)
            self.sections.append((va, max(vsize, rawsize), rawsize, rawptr))
            self.section_info.append((self.section_names[-1], vsize, rawsize, _u32(data, base + 36)))
        self.first_va = min((s[0] for s in self.sections), default=0)

    def off(self, rva):
        if rva < self.first_va:
            return rva
        for va, size, rawsize, rawptr in self.sections:
            if va <= rva < va + size:
                if rva - va >= rawsize:
                    raise PeError("RVA 0x%x is in the uninitialised part of its section (no file bytes)" % rva)
                return rawptr + (rva - va)
        raise PeError("RVA 0x%x is in no section" % rva)

    def directory(self, index):
        if index < len(self.dirs):
            return self.dirs[index]
        return (0, 0)

    def _thunks(self, table_rva):
        """Yield ('ord', n) or ('name', s) for each entry of a 32-bit thunk table."""
        pos = self.off(table_rva)
        for _ in range(65536):
            entry = _u32(self.data, pos)
            pos += 4
            if entry == 0:
                return
            if entry & 0x80000000:
                yield ("ord", entry & 0xFFFF)
            else:
                yield ("name", _cstr(self.data, self.off(entry) + 2))
        raise PeError("import thunk table does not terminate")

    def imports(self):
        """Return a list of (dll, kind, symbol) with kind 'import' or 'delay'."""
        out = []
        rva, _size = self.directory(DIR_IMPORT)
        if rva:
            pos = self.off(rva)
            for _ in range(4096):
                if pos + 20 > len(self.data):
                    raise PeError("truncated import directory")
                oft, _ts, _fwd, name, ft = struct.unpack_from("<5I", self.data, pos)
                pos += 20
                if oft == 0 and name == 0 and ft == 0:
                    break
                dll = _cstr(self.data, self.off(name))
                for k, sym in self._thunks(oft or ft):
                    out.append((dll, "import", sym if k == "name" else "#%d" % sym))
            else:
                raise PeError("import directory does not terminate")
        rva, _size = self.directory(DIR_DELAY_IMPORT)
        if rva:
            pos = self.off(rva)
            for _ in range(4096):
                if pos + 32 > len(self.data):
                    raise PeError("truncated delay-import directory")
                attrs, name, _mod, _iat, int_rva = struct.unpack_from("<5I", self.data, pos)
                pos += 32
                if attrs == 0 and name == 0 and int_rva == 0:
                    break
                if not attrs & 1:
                    raise PeError("delay-import descriptor uses virtual addresses, not RVAs")
                dll = _cstr(self.data, self.off(name))
                for k, sym in self._thunks(int_rva):
                    out.append((dll, "delay", sym if k == "name" else "#%d" % sym))
            else:
                raise PeError("delay-import directory does not terminate")
        return out

    def exports(self):
        """Return the list of exported names (named exports only; an ordinal-only export has none)."""
        rva, _size = self.directory(DIR_EXPORT)
        if not rva:
            return []
        pos = self.off(rva)
        if pos + 40 > len(self.data):
            raise PeError("truncated export directory")
        nnames = _u32(self.data, pos + 24)
        names_rva = _u32(self.data, pos + 32)
        if nnames > 65536:
            raise PeError("export directory claims %d names" % nnames)
        if nnames == 0:
            return []
        if names_rva == 0:
            raise PeError("export directory has %d names but no name table" % nnames)
        table = self.off(names_rva)
        out = []
        for i in range(nnames):
            out.append(_cstr(self.data, self.off(_u32(self.data, table + 4 * i))))
        return out

    def unnamed_exports(self):
        """How many exported functions have no name (ordinal-only exports): a name list alone would not show them."""
        rva, _size = self.directory(DIR_EXPORT)
        if not rva:
            return 0
        pos = self.off(rva)
        if pos + 40 > len(self.data):
            raise PeError("truncated export directory")
        nfuncs = _u32(self.data, pos + 20)
        nnames = _u32(self.data, pos + 24)
        funcs_rva = _u32(self.data, pos + 28)
        if nfuncs > 65536 or nnames > 65536:
            raise PeError("export directory claims %d functions and %d names" % (nfuncs, nnames))
        if nfuncs == 0:
            return 0
        if funcs_rva == 0:
            raise PeError("export directory has %d functions but no function table" % nfuncs)
        table = self.off(funcs_rva)
        present = sum(1 for i in range(nfuncs) if _u32(self.data, table + 4 * i) != 0)
        return max(0, present - nnames)
