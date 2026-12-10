.PHONY: install-shortcuts dry-run-shortcuts configure-shortcuts uninstall-shortcuts install-entrymap uninstall-entrymap test-entrymap validate-entrymap-apragma

PYTHON ?= python3
ENTRYMAP_PYTHON ?= $(HOME)/.local/share/clib-entrymap/venv/bin/python
APRAGMA_PYTHON ?= $(HOME)/miniconda3/envs/new_spice/bin/python
APRAGMA_REPO ?= $(HOME)/apragma
APRAGMA_DEMO_FLAGS ?=

.PHONY: gsig test-gsig

install-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py

dry-run-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py --dry-run

configure-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py --configure-only

uninstall-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py --uninstall

install-entrymap:
	$(PYTHON) tools/entrymap/install.py --python "$(PYTHON)"

uninstall-entrymap:
	$(PYTHON) tools/entrymap/install.py --uninstall

test-entrymap:
	$(ENTRYMAP_PYTHON) -m pytest -q tools/entrymap/tests

validate-entrymap-apragma:
	$(ENTRYMAP_PYTHON) tools/entrymap/integration/apragma_demo.py --python "$(APRAGMA_PYTHON)" --repo "$(APRAGMA_REPO)" $(APRAGMA_DEMO_FLAGS)

gsig: bin/gsig

bin/gsig: tools/gaussian_shift/main.cpp
	@mkdir -p $(@D)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -std=c++17 -Wall -Wextra -Wpedantic $< $(LDFLAGS) $(LDLIBS) -o $@

test-gsig: gsig
	$(PYTHON) tools/gaussian_shift/tests/test_cli.py --binary "$(CURDIR)/bin/gsig"
