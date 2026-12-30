/* sdk/civml_thiscall.h
 *
 * Purpose: the thiscall helper of the module SDK (SDK-001 item 8, 11.10). It holds no code,
 *          one macro: CIVML_THISCALL, the calling convention of the mod DLL's exported member
 *          functions (MSVC 7.1 __thiscall: `this` in ECX, the other arguments on the stack,
 *          callee pops).
 * Authors: Matt Modene (@mattmodene)
 *
 * Use
 *   - A replacement for a member function:   ret CIVML_THISCALL name(void* self, args...)
 *   - A call to a member function (an export, or the *original_out of detour/interpose),
 *     through a pointer of type:             ret (CIVML_THISCALL *)(void* self, args...)
 *
 * The macro is
 *   - __attribute__((thiscall)) under GCC and Clang on i686,
 *   - __thiscall under MSVC on i686,
 *   - empty on any other target (so the header-as-C check compiles on a 64-bit host),
 *   - an #error on an i686 compiler that is neither.
 *
 * The MSVC branch is unverified: no MSVC compiler was available, so it has not been compiled, in C
 * or C++ mode or on any MSVC version. The GCC and Clang branch is the one checked.
 *
 * Covered: integer, pointer and enum returns; 64-bit returns in EDX:EAX; floating returns in ST0.
 * Not covered: a variadic member function (it is not __thiscall in MSVC); a struct returned by
 * value, until a test shows the compilers agree.
 *
 * The pinned compiler emits the MSVC convention for it (checked off-game on 2026-11-30 by compiling
 * a probe and reading the generated code: `ret 8` for two stack arguments; [observed: compile],
 * not a game run).
 */
#ifndef CIVML_SDK_THISCALL_H
#define CIVML_SDK_THISCALL_H

#if defined(__i386__) || defined(_M_IX86)
#  if defined(__GNUC__) || defined(__clang__)
#    define CIVML_THISCALL __attribute__((thiscall))
#  elif defined(_MSC_VER) /* UNVERIFIED: no MSVC was available; this branch has never been compiled */
#    define CIVML_THISCALL __thiscall
#  else
#    error "civml_thiscall.h: an i686 compiler that is neither GCC, Clang nor MSVC"
#  endif
#else
#  define CIVML_THISCALL
#endif

/* ISO C forbids an empty translation unit when the macro above is its only content; this
 * typedef is that declaration and has no other use. */
typedef int civml_thiscall_header_unit;

#endif /* CIVML_SDK_THISCALL_H */
