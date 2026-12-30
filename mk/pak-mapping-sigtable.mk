# mk/pak-mapping-sigtable.mk
#
# Purpose: the pak-mapping module's own compile-in signature table (vendor/loader/lib/sigtable/sigtable.h): the windows of the exe images
#          whose file stem is `pak-mapping-*` (seven of the Steam build and seven of the GOG build) and no other. The vendored
#          tools/gen-sigtable.py writes it into $(BUILD)/gen/sigtable_pak_mapping.cpp (never committed); only this module and its tests
#          link it, and the shared exe table leaves these windows out (mk/sigtable.mk). Included by mk/sigtable.mk. It defines no DLL
#          and no archive.
# Authors: Matt Modene (@mattmodene)

SIGTABLE_SRC_pak_mapping := $(BUILD)/gen/sigtable_pak_mapping.cpp
SIGTABLE_INPUTS_pak_mapping := $(sort $(wildcard signatures/exe-*/pak-mapping-*.sighash))
$(eval $(call flags_stamp,$(BUILD)/gen/.sigfiles-pak-mapping,exe-* / pak-mapping-* / $(SIGTABLE_INPUTS_pak_mapping)))

$(SIGTABLE_SRC_pak_mapping): $(LOADER_PREFIX)tools/gen-sigtable.py $(LOADER_PREFIX)tools/hash-signature.py $(SIGTABLE_INPUTS_pak_mapping) $(BUILD)/gen/.sigfiles-pak-mapping | verify-vendor
	@mkdir -p $(dir $@)
	python3 -I -B $(LOADER_PREFIX)tools/gen-sigtable.py --signatures signatures --out $@ --images 'exe-*' --names 'pak-mapping-*'
