# mk/modules.mk
#
# Purpose: where the module DLLs join the build. A fix is `modules/<id>/` and an adapter
#          `adapters/<mod>/<id>/` (CEF-001 item 1, CEF-003); each directory carries a `module.mk`
#          that adds its DLL with the vendored add_dll macro:
#              $(eval $(call add_dll,NAME,SOURCES,LIBS[,EXTRA_COMPILE_FLAGS[,LINK_INPUTS[,ARCHIVES]]]))
#          (shared code goes in a library built with add_target_lib). The DLL then needs a line in
#          tools/size-budget.txt, and every import it uses a line in vendor/loader/tools/
#          import-allowlist.txt, which is the loader's vendored list: an import it lacks is a change to the loader's list,
#          made in the loader and re-vendored. The gates read before this file take their DLL prerequisites here.
# Authors: Matt Modene (@mattmodene)

# The automation module (modules/automation/) is never in the default list: it is built only by its own target,
# never by `make build` (AGENTS.md hard constraints; `check-automation-separate` in mk/automation.mk holds this line).
-include $(filter-out modules/automation/%,$(wildcard modules/*/module.mk)) $(wildcard adapters/*/*/module.mk)

# A rule's prerequisites are expanded where the rule is read, and these gates (mk/gates.mk, mk/oracle.mk, mk/automation.mk) are
# read before the modules above fill DLLS: without these lines `make check-size` on a clean tree finds no DLL to read, and
# after a source change it reads the old DLL.
$(DLL_GATES) selftest-gates: $(DLLS)
check-no-ctors: $(PRELINK_ARCHIVES)
