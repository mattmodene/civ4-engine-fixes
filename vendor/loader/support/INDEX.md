# vendor/loader/support Index

**Purpose**: The one loader source file the vendored build links into every DLL (CEF-001 item 6, amendment 2026-12-01). Lists direct children only.
**Last Updated**: 2026-12-01
**Authors**: Matt Modene ([@mattmodene](https://github.com/mattmodene))

---

## Files in This Directory

- **[minicrt.cpp](./minicrt.cpp)** - `memcpy`, `memmove`, `memset` and `memcmp` as plain byte loops, linked into every CRT-free DLL
