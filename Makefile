.PHONY: install-shortcuts dry-run-shortcuts configure-shortcuts uninstall-shortcuts

install-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py

dry-run-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py --dry-run

configure-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py --configure-only

uninstall-shortcuts:
	python3 tools/my_action/install_ubuntu_shortcuts.py --uninstall
