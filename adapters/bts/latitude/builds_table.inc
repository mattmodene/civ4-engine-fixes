// adapters/bts/latitude/builds_table.inc
//
// Purpose: the builds of the stock Beyond the Sword latitude adapter (included by builds.cpp inside its anonymous
//          namespace). One entry per supported build of the unmodded game DLL; each build joins only with its own
//          coverage read (FIX-002 item 3).
// Authors: Matt Modene (@mattmodene)

// The two builds read in Spike L4 (docs/latitude-stock-bts.md), each with its own coverage read. Their `.text` sections
// are byte-identical, so the window, its RVA and the row offset are the same; the CodeView records differ, so the
// identity set names two builds. Identity: CodeView GUID and age 1 [binary: GOG and Steam DLL, the debug directory,
// read 2026-12-02]. No PDB ships with the stock DLL.
//
// Row offset 6: the plot's row is a signed 16-bit field at byte 6 of the plot object [binary: GOG and Steam .text, the
// latitude function's own load of the plot's row (a sign-extending 16-bit load at displacement 6 from the plot pointer;
// the load of the column is the same at 4), read 2026-12-02 from the local copy of each DLL under the Civilization IV
// exception]. That displacement lies inside the hashed entry window (signatures/dll-bts-gog-4a0c246c/ and
// dll-bts-steam-53674f83/: unmasked, so the window's hash covers it), so a DLL that matches the window has the field
// there. Cross-checked against [source: published Firaxis SDK, the plot class, read 2026-12-02, read only and not
// copied]: the class has a virtual destructor (a pointer at 0), then two 16-bit fields, the column and the row, as the
// first data members: 4 and 6.
constexpr Build kTable[] = {
    {identity::from_text("8263F97A-31C1-4907-BA88-7DF71FCA058B", 1), "bts-gog-4a0c246c", 6},
    {identity::from_text("B13880FE-CB0D-40D9-B9A2-647A1E077283", 1), "bts-steam-53674f83", 6},
};
