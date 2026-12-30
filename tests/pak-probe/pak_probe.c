// The format probe of the pak mapping trace's log filter (docs/pak-mapping-trace-tooling-design.md, section 2.2).
// It makes, in a fixed order, the calls whose trace lines the filter has to read, and prints what a line must show:
// its process and thread ids, each handle and the view's address. Run by tests/pak-probe/run.sh under a Wine or
// Proton build in a throwaway prefix. Deliberately not named like the game.
//
// Usage: pak-probe.exe INI-DIR FPK-PATH     (both as Windows paths; the folder holds CivilizationIV.ini)

#include <stdio.h>
#include <windows.h>

static void read_ini(const char *how, const char *path)
{
    char buffer[64];
    DWORD got = 0;
    HANDLE file = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        printf("ini %s path=%s FAILED error=%lu\n", how, path, GetLastError());
        return;
    }
    ReadFile(file, buffer, sizeof buffer, &got, NULL);
    printf("ini %s path=%s handle=%p read=%lu\n", how, path, (void *)file, got);
    fflush(stdout);
    CloseHandle(file);
}

int main(int argc, char **argv)
{
    char full[MAX_PATH], brief[MAX_PATH];
    HANDLE file, section;
    void *view;

    if (argc != 3 || !SetCurrentDirectoryA(argv[1]))
        return 2;
    printf("pid=%04lx tid=%04lx\n", GetCurrentProcessId(), GetCurrentThreadId());
    fflush(stdout);

    snprintf(full, sizeof full, "%s\\CivilizationIV.ini", argv[1]);
    read_ini("full", full);
    if (GetShortPathNameA(full, brief, sizeof brief) == 0)
        return 3;
    read_ini("short", brief);
    read_ini("relative", "CivilizationIV.ini");

    file = CreateFileA(argv[2], GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        printf("fpk FAILED error=%lu length=%zu\n", GetLastError(), strlen(argv[2]));
        return 4;
    }
    section = CreateFileMappingA(file, NULL, PAGE_READONLY, 0, 0, NULL);
    if (section == NULL)
        return 5;
    view = MapViewOfFile(section, FILE_MAP_READ, 0, 0, 0);
    if (view == NULL)
        return 6;
    printf("fpk length=%zu file=%p section=%p view=%p first=%02x\n", strlen(argv[2]), (void *)file, (void *)section, view,
           *(const unsigned char *)view);
    fflush(stdout);
    UnmapViewOfFile(view);
    CloseHandle(section);
    CloseHandle(file);
    printf("done\n");
    return 0;
}
