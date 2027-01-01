.PHONY: validate checksums checksums-check test install-user install-user-standalone install-user-both install-project install-project-standalone install-project-both uninstall-user uninstall-user-standalone uninstall-user-both uninstall-project uninstall-project-standalone uninstall-project-both

export PROJECT_DIR

validate:
	python3 tests/test_validate_skill.py
	python3 tests/test_skill_contract_parity.py
	python3 scripts/validate_skill.py SKILL.md
	python3 scripts/validate_skill.py standalone/SKILL.md
	python3 scripts/validate_release.py

checksums:
	python3 scripts/validate_checksums.py --write

checksums-check:
	python3 scripts/validate_checksums.py

test: validate checksums-check
	python3 tests/test_validate_checksums.py
	python3 tests/test_checksum_paths.py
	python3 tests/test_ci_coverage.py
	python3 tests/test_workflow_pinning.py
	bash tests/test_installers.sh
	python3 tests/test_standalone_parity.py
	python3 tests/test_makefile_targets.py
	@if command -v pwsh >/dev/null 2>&1; then \
		pwsh -NoLogo -NoProfile -NonInteractive -File tests/test_installers.ps1; \
	else \
		echo "pwsh not found; skipping PowerShell installer tests"; \
	fi

install-user:
	bash ./install.sh --scope user

install-user-standalone:
	bash ./install.sh --variant standalone --scope user

install-project:
	@test -n "$$PROJECT_DIR" || (echo "PROJECT_DIR is required" >&2; exit 1)
	bash ./install.sh --scope project --project-dir "$$PROJECT_DIR"

install-user-both:
	bash ./install.sh --variant both --scope user

install-project-standalone:
	@test -n "$$PROJECT_DIR" || (echo "PROJECT_DIR is required" >&2; exit 1)
	bash ./install.sh --variant standalone --scope project --project-dir "$$PROJECT_DIR"

install-project-both:
	@test -n "$$PROJECT_DIR" || (echo "PROJECT_DIR is required" >&2; exit 1)
	bash ./install.sh --variant both --scope project --project-dir "$$PROJECT_DIR"

uninstall-user:
	bash ./uninstall.sh --scope user --yes

uninstall-user-standalone:
	bash ./uninstall.sh --variant standalone --scope user --yes

uninstall-user-both:
	bash ./uninstall.sh --variant both --scope user --yes

uninstall-project:
	@test -n "$$PROJECT_DIR" || (echo "PROJECT_DIR is required" >&2; exit 1)
	bash ./uninstall.sh --scope project --project-dir "$$PROJECT_DIR" --yes

uninstall-project-standalone:
	@test -n "$$PROJECT_DIR" || (echo "PROJECT_DIR is required" >&2; exit 1)
	bash ./uninstall.sh --variant standalone --scope project --project-dir "$$PROJECT_DIR" --yes

uninstall-project-both:
	@test -n "$$PROJECT_DIR" || (echo "PROJECT_DIR is required" >&2; exit 1)
	bash ./uninstall.sh --variant both --scope project --project-dir "$$PROJECT_DIR" --yes
