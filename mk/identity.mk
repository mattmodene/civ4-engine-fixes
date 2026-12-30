# mk/identity.mk
#
# Purpose: the native test of lib/identity, the CodeView identity of a game DLL build. The library is header only, so it needs
#          no library line: the adapters include it.
# Authors: Matt Modene (@mattmodene)

$(eval $(call add_native_test,test-identity,tests/identity/test_identity.cpp))
