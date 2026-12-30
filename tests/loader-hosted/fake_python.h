// tests/loader-hosted/fake_python.h
//
// Purpose: a small FAKE Python 2.4 C API for the loader-hosted tests of the latitude adapters (test_c2c_latitude.cpp,
//          test_bts_latitude.cpp). It is what the loader's real Python bridge (core/pybridge.cpp) is pointed at through
//          the host environment's `python_lookup`, so the adapters' session gate runs through the loader's REAL
//          `session_gate` (core/modhost.cpp, core/policy.cpp, core/pybridge.cpp) and not through a fake of it. The
//          fake answers the three functions of the bridge's own text (`call_mapscript`, `map_info`, `session_kind`)
//          with scripted values: it does not run the text, it recognises the function objects the text's "run"
//          leaves behind. Synthetic and tiny: no byte of the game or of a library, no Python.
//          Header-only, for one test binary at a time (every function is inline). Hosted test code, not part of a DLL.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_LOADER_HOSTED_FAKE_PYTHON_H
#define CIV4CEF_TESTS_LOADER_HOSTED_FAKE_PYTHON_H

#include <stdarg.h>
#include <string.h>

#include "support/pyapi.h"
#include "vendor/loader/tests/native/testkit.h"

namespace fakepy {

using namespace civ4ml;

enum Kind { kFree = 0, kInt, kTuple, kDict, kFn, kOther };

struct Obj {   // starts like Python 2.4's PyObject (the bridge reads only `type->tp_name` of a str, which none is here)
    int      rc;
    PyTypeHead* type;
    Kind     kind;
    long     iv;
    Obj*     items[8];
    const char* keys[8];
    int      n;
};

// What the fake game answers. `session` is the value session_kind() returns (1 single, 2 network, 3 hotseat, 4 PBEM);
// a value outside 1..4 is a bad result (the host then reads "kind=unknown").
struct State {
    bool initialised = true;
    bool encodings = true;     // `encodings` is in sys.modules (a marker of the bridge's readiness latch)
    bool app_interface = false; // `CvAppInterface` (the exe's entry-point module) is in sys.modules: the other marker
                                // (SDK-003 item 11 in civ4-mod-loader)
    long session = 1;
    long info[6] = {96, 136, 0, 0, 90, -90};   // grid w, h, wrap x, wrap y, top lat, bottom lat
    long bottom_row = 0;
    long top_row = 63;
    unsigned session_calls = 0;
    unsigned info_calls = 0;
    unsigned script_calls = 0;
    // The module-named call (`call_loaded` and `call_cold`: python_call): how often it ran, with which names and
    // which of the two, what it answers, and whether the fake game raises instead.
    unsigned pycalls = 0;
    unsigned pycalls_cold = 0;
    char     py_module[72] = {};
    char     py_function[72] = {};
    long     pycall_result = 0;
    bool     pycall_raise = false;
    // AgentRepl's command hand-over, `automationNext` (channel P, CEF-005 item 12): counted apart (it is in `pycalls` too) and
    // answered with its own result, so a test can hand one command over while the menu entry answers 0.
    unsigned next_calls = 0;
    long     next_result = 0;
};

inline State g_py;
// Every member of the loader's PyTypeHead (support/pyapi.h): refcount, type, size, tp_name, tp_basicsize, tp_itemsize, the
// slots, tp_flags. tp_flags 0 is a static (not heap) type, as the built-in types are, so the loader's heap-type refusals do not apply.
inline PyTypeHead g_type = {1, nullptr, 0, "object", 0, 0, {}, 0};
inline Obj g_pool[256];
inline unsigned g_next = 0;
inline Obj g_sysmods;
inline Obj g_builtin;
inline Obj g_dummy;

inline Obj* P(PyObj* o) { return reinterpret_cast<Obj*>(o); }
inline PyObj* O(Obj* o) { return reinterpret_cast<PyObj*>(o); }

inline Obj* make(Kind k, long iv = 0, int n = 0) {
    TK_CHECK(g_next < sizeof g_pool / sizeof g_pool[0]);
    Obj* o = &g_pool[g_next++ % (sizeof g_pool / sizeof g_pool[0])];
    memset(o, 0, sizeof *o);
    o->rc = 1;
    o->type = &g_type;
    o->kind = k;
    o->iv = iv;
    o->n = n;
    return o;
}

inline int CIVML_CDECL f_is_init() { return g_py.initialised ? 1 : 0; }
inline const char* CIVML_CDECL f_version() { return "2.4.1 (#65, Mar 30 2005)"; }
inline int CIVML_CDECL f_ensure() { return 5; }
inline void CIVML_CDECL f_release(int) {}
inline PyObj* CIVML_CDECL f_initmodule(const char*, PyMethodDef*, const char*, PyObj*, int) { return O(&g_dummy); }
inline PyObj* CIVML_CDECL f_modules() { return O(&g_sysmods); }
inline PyObj* CIVML_CDECL f_addmodule(const char*) { return O(&g_builtin); }
inline PyObj* CIVML_CDECL f_dict_new() { return O(make(kDict)); }
inline PyObj* CIVML_CDECL f_dict_get(PyObj* d, const char* key) {
    Obj* o = P(d);
    if (o == &g_sysmods) {
        const bool held = (g_py.encodings && strcmp(key, "encodings") == 0) ||
                          (g_py.app_interface && strcmp(key, "CvAppInterface") == 0);
        return held ? O(&g_builtin) : nullptr;
    }
    for (int i = 0; i < o->n; ++i) {
        if (strcmp(o->keys[i], key) == 0) {
            return O(o->items[i]);
        }
    }
    return nullptr;
}
inline int CIVML_CDECL f_dict_set(PyObj* d, const char* key, PyObj* v) {
    Obj* o = P(d);
    TK_CHECK(o->n < 8);
    static char store[64][24];
    static unsigned next = 0;
    char* k = store[next++ % 64];
    strncpy(k, key, 23);
    k[23] = 0;
    o->keys[o->n] = k;
    o->items[o->n++] = P(v);
    return 0;
}
// The bridge's own text is "run" in its globals: the fake leaves the function objects the text defines. The two functions of the module-named call
// (`call_loaded`, `call_cold`: python_call) are looked up with the rest and never called by the latitude adapters.
inline PyObj* CIVML_CDECL f_run(const char*, int, PyObj* globals, PyObj*, void*) {
    f_dict_set(globals, "call_mapscript", O(make(kFn, 1)));
    f_dict_set(globals, "map_info", O(make(kFn, 2)));
    f_dict_set(globals, "session_kind", O(make(kFn, 3)));
    f_dict_set(globals, "call_loaded", O(make(kFn, 4)));
    f_dict_set(globals, "call_cold", O(make(kFn, 5)));
    return O(&g_dummy);
}
inline PyObj* CIVML_CDECL f_getattr(PyObj*, const char*) { return nullptr; }
inline Obj* tuple_of(int n) { return make(kTuple, 0, n); }
inline PyObj* CIVML_CDECL f_call(PyObj* fn, const char* fmt, ...) {
    const long which = P(fn)->iv;
    if (which == 4 || which == 5) {   // call_loaded (4) and call_cold (5): fmt is "ss", the module and the function
        ++g_py.pycalls;
        g_py.pycalls_cold += which == 5 ? 1u : 0u;
        if (fmt != nullptr && fmt[0] == 's' && fmt[1] == 's') {
            va_list ap;
            va_start(ap, fmt);
            const char* m = va_arg(ap, const char*);
            const char* f = va_arg(ap, const char*);
            strncpy(g_py.py_module, m, sizeof g_py.py_module - 1);
            strncpy(g_py.py_function, f, sizeof g_py.py_function - 1);
            va_end(ap);
        }
        const bool next = strcmp(g_py.py_function, "automationNext") == 0;
        g_py.next_calls += next ? 1u : 0u;
        if (g_py.pycall_raise) {
            return nullptr;
        }
        Obj* t = tuple_of(2);
        t->items[0] = make(kInt, 1);
        t->items[1] = make(kInt, next ? g_py.next_result : g_py.pycall_result);
        if (next) {
            g_py.next_result = 0;   // handed over once (AgentRepl marks it taken)
        }
        return O(t);
    }
    if (which == 3) {
        ++g_py.session_calls;
        return O(make(kInt, g_py.session));
    }
    if (which == 2) {
        ++g_py.info_calls;
        Obj* t = tuple_of(6);
        for (int i = 0; i < 6; ++i) {
            t->items[i] = make(kInt, g_py.info[i]);
        }
        return O(t);
    }
    ++g_py.script_calls;
    const char* name = "";
    if (fmt != nullptr && fmt[0] == 's') {
        va_list ap;
        va_start(ap, fmt);
        name = va_arg(ap, const char*);
        va_end(ap);
    }
    Obj* t = tuple_of(2);
    t->items[0] = make(kInt, 1);
    t->items[1] = make(kInt, strcmp(name, "getLatitudeTopRow") == 0 ? g_py.top_row : g_py.bottom_row);
    return O(t);
}
inline PyObj* CIVML_CDECL f_err_occurred() { return nullptr; }
inline void CIVML_CDECL f_err_fetch(PyObj** t, PyObj** v, PyObj** tb) { *t = *v = *tb = nullptr; }
inline void CIVML_CDECL f_err_clear() {}
inline void CIVML_CDECL f_err_restore(PyObj*, PyObj*, PyObj*) {}   // the loader's bridge gives back what Err_Fetch took
inline void CIVML_CDECL f_decref(PyObj*) {}   // objects live in a ring pool; nothing is freed
inline int CIVML_CDECL f_parse_o(PyObj*, const char*, ...) { return 0; }
inline PyObj* CIVML_CDECL f_bool(long v) { return O(make(kInt, v != 0 ? 1 : 0)); }
inline PyObj* CIVML_CDECL f_int(long v) { return O(make(kInt, v)); }
inline long CIVML_CDECL f_asint(PyObj* o) { return o != nullptr && P(o)->kind == kInt ? P(o)->iv : -1L; }
inline PyObj* CIVML_CDECL f_str(const char*, int) { return nullptr; }
inline int CIVML_CDECL f_strsize(PyObj*, char**, int*) { return -1; }
inline PyObj* CIVML_CDECL f_list_new(int) { return nullptr; }
inline int CIVML_CDECL f_list_set(PyObj*, int, PyObj*) { return -1; }
inline PyObj* CIVML_CDECL f_tuple_get(PyObj* t, int i) {
    Obj* o = P(t);
    return (o == nullptr || o->kind != kTuple || i < 0 || i >= o->n) ? nullptr : O(o->items[i]);
}
inline PyObj* CIVML_CDECL f_build(const char*, ...) { return O(&g_dummy); }

struct Entry {
    const char* name;
    void*       fn;
};

// The lookup the host environment takes (`HostEnv::python_lookup`). The two optional unicode entries are absent.
inline void* lookup(void*, const char* name) {
    const Entry table[] = {
        {"Py_IsInitialized", reinterpret_cast<void*>(f_is_init)},
        {"Py_GetVersion", reinterpret_cast<void*>(f_version)},
        {"PyGILState_Ensure", reinterpret_cast<void*>(f_ensure)},
        {"PyGILState_Release", reinterpret_cast<void*>(f_release)},
        {"Py_InitModule4", reinterpret_cast<void*>(f_initmodule)},
        {"PyImport_GetModuleDict", reinterpret_cast<void*>(f_modules)},
        {"PyImport_AddModule", reinterpret_cast<void*>(f_addmodule)},
        {"PyDict_New", reinterpret_cast<void*>(f_dict_new)},
        {"PyDict_GetItemString", reinterpret_cast<void*>(f_dict_get)},
        {"PyDict_SetItemString", reinterpret_cast<void*>(f_dict_set)},
        {"PyRun_StringFlags", reinterpret_cast<void*>(f_run)},
        {"PyObject_GetAttrString", reinterpret_cast<void*>(f_getattr)},
        {"PyObject_CallFunction", reinterpret_cast<void*>(f_call)},
        {"PyErr_Occurred", reinterpret_cast<void*>(f_err_occurred)},
        {"PyErr_Fetch", reinterpret_cast<void*>(f_err_fetch)},
        {"PyErr_Clear", reinterpret_cast<void*>(f_err_clear)},
        {"PyErr_Restore", reinterpret_cast<void*>(f_err_restore)},
        {"Py_DecRef", reinterpret_cast<void*>(f_decref)},
        {"PyArg_ParseTuple", reinterpret_cast<void*>(f_parse_o)},
        {"PyBool_FromLong", reinterpret_cast<void*>(f_bool)},
        {"PyInt_FromLong", reinterpret_cast<void*>(f_int)},
        {"PyInt_AsLong", reinterpret_cast<void*>(f_asint)},
        {"PyString_FromStringAndSize", reinterpret_cast<void*>(f_str)},
        {"PyString_AsStringAndSize", reinterpret_cast<void*>(f_strsize)},
        {"PyList_New", reinterpret_cast<void*>(f_list_new)},
        {"PyList_SetItem", reinterpret_cast<void*>(f_list_set)},
        {"PyTuple_GetItem", reinterpret_cast<void*>(f_tuple_get)},
        {"Py_BuildValue", reinterpret_cast<void*>(f_build)},
    };
    for (const Entry& e : table) {
        if (strcmp(e.name, name) == 0) {
            return e.fn;
        }
    }
    return nullptr;
}

// A fresh fake game: single player, the 96x136 map of the unit tests with the band 0..63.
inline void reset() {
    g_py = State();
    g_next = 0;
    memset(&g_sysmods, 0, sizeof g_sysmods);
    memset(&g_builtin, 0, sizeof g_builtin);
    memset(&g_dummy, 0, sizeof g_dummy);
    g_sysmods.rc = g_builtin.rc = g_dummy.rc = 1000;
    g_sysmods.type = g_builtin.type = g_dummy.type = &g_type;
    g_sysmods.kind = kDict;
    g_builtin.kind = kOther;
    g_dummy.kind = kOther;
}

}  // namespace fakepy

#endif  // CIV4CEF_TESTS_LOADER_HOSTED_FAKE_PYTHON_H
