# ------------------------------------------------------------------------------
# bdwn - Debian package build
# ------------------------------------------------------------------------------
VERSION    := 0.18.1
GIT_COMMIT := $(shell git rev-parse --short HEAD 2>/dev/null || echo "nogit")
IMAGE_NAME := bdwn
DEB_VER    := $(VERSION)+git$(GIT_COMMIT)
DEB_ARCH   := all
DEB_NAME   := $(IMAGE_NAME)_$(DEB_VER)_$(DEB_ARCH)
DEB_LV_NAME := $(IMAGE_NAME)-libvirt_$(DEB_VER)_$(DEB_ARCH)
DEB_SRV_NAME := $(IMAGE_NAME)-server_$(DEB_VER)_$(DEB_ARCH)
DEB_GUI_NAME := $(IMAGE_NAME)-gui_$(DEB_VER)_$(DEB_ARCH)

REPO       := deb.repo.local
REPO_USER  := tiix
REPO_CA    := ca.crt

-include config.mk

.DEFAULT_GOAL := help
.PHONY: help deb push-deb clean

## help      : Show this help message
help:
	@grep -E '^## ' Makefile | sed 's/^## /  /'

## deb       : Build the Debian package (output: ./$(DEB_NAME).deb)
deb:
	printf '$(IMAGE_NAME) ($(DEB_VER)) trixie; urgency=medium\n\n  * Build from git commit $(GIT_COMMIT)\n\n -- Tom <tom@localhost>  $(shell date -R)\n' > debian/changelog
	chmod +x debian/rules
	dpkg-buildpackage -us -uc -b
	mv ../$(DEB_NAME).deb ../$(DEB_LV_NAME).deb ../$(DEB_SRV_NAME).deb ../$(DEB_GUI_NAME).deb ../$(IMAGE_NAME)_$(DEB_VER)_*.buildinfo ../$(IMAGE_NAME)_$(DEB_VER)_*.changes .

## push-deb  : Push the Debian packages to the gitea repo
push-deb: deb
	for deb in $(DEB_NAME).deb $(DEB_LV_NAME).deb $(DEB_SRV_NAME).deb $(DEB_GUI_NAME).deb; do \
		curl -n --cacert $(REPO_CA) \
			--upload-file $$deb \
			https://$(REPO)/api/packages/$(REPO_USER)/debian/pool/trixie/main/upload; \
	done

## clean     : Remove all build artifacts
clean:
	-rm -f bdwn*.deb bdwn*.buildinfo bdwn*.changes
	-dh_clean 2>/dev/null || true
	-rm -f $(DEB_NAME).deb $(IMAGE_NAME)_$(DEB_VER)_*.buildinfo $(IMAGE_NAME)_$(DEB_VER)_*.changes
