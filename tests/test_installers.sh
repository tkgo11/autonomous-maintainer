#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
TMP="$(CDPATH='' cd -- "$TMP" && pwd -P)"
cleanup() { rm -rf -- "$TMP"; }
trap cleanup EXIT

assert_package() {
  local source_dir="$1"
  local target_dir="$2"
  local rel
  for rel in SKILL.md agents/openai.yaml assets/icon.svg; do
    [[ -f "$target_dir/$rel" ]] || {
      echo "missing installed package file: $target_dir/$rel" >&2
      exit 1
    }
    cmp "$source_dir/$rel" "$target_dir/$rel"
  done
}

assert_package_removed() {
  local target_dir="$1"
  local rel
  for rel in SKILL.md agents/openai.yaml assets/icon.svg; do
    [[ ! -e "$target_dir/$rel" && ! -L "$target_dir/$rel" ]] || {
      echo "managed package file survived uninstall: $target_dir/$rel" >&2
      exit 1
    }
  done
}

expect_failure() {
  if "$@" > "$TMP/expected-failure.log" 2>&1; then
    printf 'expected command to fail: %s\n' "$*" >&2
    cat "$TMP/expected-failure.log" >&2
    exit 1
  fi
}

# Bot-managed CI configuration is not a distributable skill artifact.
python3 - "$ROOT" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]) / "scripts"))
from validate_checksums import tracked_paths

paths = set(tracked_paths())
assert "renovate.json" not in paths, "Renovate config must not break package checksums"
assert not any(p.startswith(".github/") for p in paths), "CI files are not skill artifacts"
assert {"SKILL.md", "standalone/SKILL.md", "install.sh", "uninstall.sh"} <= paths
PY

python3 "$ROOT/scripts/validate_skill.py" "$ROOT/SKILL.md"
python3 "$ROOT/scripts/validate_skill.py" "$ROOT/standalone/SKILL.md"

# Validator contract fixtures.
FIXTURE="$TMP/fixture-skill"
mkdir -p "$FIXTURE/agents" "$FIXTURE/assets"
cp "$ROOT/agents/openai.yaml" "$FIXTURE/agents/openai.yaml"
cp "$ROOT/assets/icon.svg" "$FIXTURE/assets/icon.svg"

# A skill document whose invocation table drops an enforced option must fail.
sed '/^| .permission_fallback./d' "$ROOT/SKILL.md" > "$FIXTURE/SKILL.md"
if python3 "$ROOT/scripts/validate_skill.py" "$FIXTURE/SKILL.md" >/dev/null 2>&1; then
  echo 'expected option-table drift to fail validation' >&2
  exit 1
fi

# A quoted frontmatter name is normalized by the validator and must still pass.
sed 's/^name: autonomous-maintainer$/name: "autonomous-maintainer"/' "$ROOT/SKILL.md" > "$FIXTURE/SKILL.md"
python3 "$ROOT/scripts/validate_skill.py" "$FIXTURE/SKILL.md"

# Metadata keys under the wrong top-level mapping must fail.
sed 's/^  display_name: .*$/  display_name: "Moved"/' "$ROOT/agents/openai.yaml" > "$FIXTURE/agents/openai.yaml"
python3 - "$FIXTURE/agents/openai.yaml" <<'PY'
import sys
lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
out, moved = [], False
for line in lines:
    if line.startswith("  display_name:"):
        continue
    out.append(line)
    if line == "policy:" and not moved:
        out.append('  display_name: "Moved"')
        moved = True
open(sys.argv[1], "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
cp "$ROOT/SKILL.md" "$FIXTURE/SKILL.md"
if python3 "$ROOT/scripts/validate_skill.py" "$FIXTURE/SKILL.md" >/dev/null 2>&1; then
  echo 'expected metadata key under wrong mapping to fail validation' >&2
  exit 1
fi
cp "$ROOT/agents/openai.yaml" "$FIXTURE/agents/openai.yaml"

# Release-version consistency validator.
RELEASE_FIXTURE="$TMP/release-fixture"
mkdir -p "$RELEASE_FIXTURE"
printf '9.9.9\n' > "$RELEASE_FIXTURE/VERSION"
printf '# Changelog\n\n## 9.9.9 — 2030-01-01\n\n- entry\n' > "$RELEASE_FIXTURE/CHANGELOG.md"
printf 'Current version: **9.9.9**.\n' > "$RELEASE_FIXTURE/README.md"
python3 "$ROOT/scripts/validate_release.py" --root "$RELEASE_FIXTURE"
printf '9.9.8\n' > "$RELEASE_FIXTURE/VERSION"
if python3 "$ROOT/scripts/validate_release.py" --root "$RELEASE_FIXTURE" >/dev/null 2>&1; then
  echo 'expected version drift to fail validation' >&2
  exit 1
fi

# A prerelease heading must not masquerade as an exact release.
printf '9.9.9\n' > "$RELEASE_FIXTURE/VERSION"
printf '# Changelog\n\n## 9.9.9-beta — 2030-01-01\n\n- entry\n' > "$RELEASE_FIXTURE/CHANGELOG.md"
if python3 "$ROOT/scripts/validate_release.py" --root "$RELEASE_FIXTURE" >/dev/null 2>&1; then
  echo 'expected prerelease heading mismatch to fail validation' >&2
  exit 1
fi

if bash "$ROOT/install.sh" --variant invalid >/dev/null 2>&1; then
  echo 'expected an unknown variant to fail' >&2
  exit 1
fi

export HOME="$TMP/home"
export CODEX_HOME="$HOME/.codex"
mkdir -p "$HOME"

for operation in install uninstall; do
  expect_failure bash "$ROOT/$operation.sh" --variant '../standalone' --dry-run
  TRAVERSAL_PROJECT="$TMP/traversal-project"
  mkdir -p "$TRAVERSAL_PROJECT/child"
  expect_failure bash "$ROOT/$operation.sh" --scope project \
    --project-dir "$TRAVERSAL_PROJECT/child/.." --dry-run
  [[ ! -e "$TRAVERSAL_PROJECT/.codex" ]]
done

bash "$ROOT/install.sh" --scope user
USER_DIR="$HOME/.codex/skills/autonomous-maintainer"
USER_FILE="$USER_DIR/SKILL.md"
assert_package "$ROOT" "$USER_DIR"
bash "$ROOT/install.sh" --scope user

bash "$ROOT/install.sh" --variant standalone --scope user
STANDALONE_USER_DIR="$HOME/.codex/skills/autonomous-maintainer-standalone"
assert_package "$ROOT/standalone" "$STANDALONE_USER_DIR"
bash "$ROOT/install.sh" --variant standalone --scope user

printf '\n# local modification\n' >> "$USER_FILE"
cp "$USER_FILE" "$TMP/local-skill"
expect_failure bash "$ROOT/install.sh" --scope user
expect_failure bash "$ROOT/install.sh" --scope user --force
cmp "$TMP/local-skill" "$USER_FILE"
cmp "$ROOT/agents/openai.yaml" "$USER_DIR/agents/openai.yaml"
cmp "$ROOT/assets/icon.svg" "$USER_DIR/assets/icon.svg"
[[ -z "$(find "$USER_DIR" -maxdepth 1 -name 'SKILL.md.backup-*' -print)" ]]

LEGACY_PROJECT="$TMP/legacy-project"
mkdir -p "$LEGACY_PROJECT/.codex/skills/autonomous-maintainer-standalone"
cp "$ROOT/standalone/SKILL.md" "$LEGACY_PROJECT/.codex/skills/autonomous-maintainer-standalone/SKILL.md"
bash "$ROOT/install.sh" --variant standalone --scope project --project-dir "$LEGACY_PROJECT"
assert_package "$ROOT/standalone" "$LEGACY_PROJECT/.codex/skills/autonomous-maintainer-standalone"

DRY_PROJECT="$TMP/dry-project"
mkdir -p "$DRY_PROJECT"
bash "$ROOT/install.sh" --scope project --project-dir "$DRY_PROJECT" --dry-run
[[ ! -e "$DRY_PROJECT/.codex/skills/autonomous-maintainer/SKILL.md" ]]
[[ ! -e "$DRY_PROJECT/.codex/skills/autonomous-maintainer/agents/openai.yaml" ]]

LINK_PROJECT="$TMP/link-project"
LINK_TARGET="$TMP/link-target"
mkdir -p "$LINK_PROJECT/.codex/skills" "$LINK_TARGET"
cp "$ROOT/SKILL.md" "$LINK_TARGET/SKILL.md"
ln -s "$LINK_TARGET" "$LINK_PROJECT/.codex/skills/autonomous-maintainer"
if bash "$ROOT/install.sh" --scope project --project-dir "$LINK_PROJECT" >/dev/null 2>&1; then
  echo 'expected symbolic-link destination to be rejected' >&2
  exit 1
fi
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$LINK_PROJECT" --yes >/dev/null 2>&1; then
  echo 'expected symbolic-link uninstallation to be rejected' >&2
  exit 1
fi
[[ -f "$LINK_TARGET/SKILL.md" ]]

# Symlinked .codex or skills ancestors must not redirect writes or deletes.
for LINK_PARENT in '.codex' '.codex/skills'; do
  case "$LINK_PARENT" in
    '.codex') CASE_NAME="codex" ;;
    *) CASE_NAME="skills" ;;
  esac
  LINK_PARENT_PROJECT="$TMP/ancestor-$CASE_NAME"
  LINK_PARENT_TARGET="$TMP/external-$CASE_NAME"
  mkdir -p "$LINK_PARENT_PROJECT" "$LINK_PARENT_TARGET"
  if [[ "$LINK_PARENT" == '.codex/skills' ]]; then
    mkdir -p "$LINK_PARENT_PROJECT/.codex"
  fi
  ln -s "$LINK_PARENT_TARGET" "$LINK_PARENT_PROJECT/$LINK_PARENT"
  if bash "$ROOT/install.sh" --scope project --project-dir "$LINK_PARENT_PROJECT" >/dev/null 2>&1; then
    echo "expected install to refuse linked ancestor: $LINK_PARENT" >&2
    exit 1
  fi
  if bash "$ROOT/uninstall.sh" --scope project --project-dir "$LINK_PARENT_PROJECT" --yes >/dev/null 2>&1; then
    echo "expected uninstall to refuse linked ancestor: $LINK_PARENT" >&2
    exit 1
  fi
  [[ ! -e "$LINK_PARENT_TARGET/skills/autonomous-maintainer/SKILL.md" ]]
  [[ ! -e "$LINK_PARENT_TARGET/autonomous-maintainer/SKILL.md" ]]
done

PROJECT="$TMP/project"
mkdir -p "$PROJECT"
bash "$ROOT/install.sh" --scope project --project-dir "$PROJECT"
PROJECT_DIR="$PROJECT/.codex/skills/autonomous-maintainer"
assert_package "$ROOT" "$PROJECT_DIR"

bash "$ROOT/install.sh" --variant standalone --scope project --project-dir "$PROJECT"
STANDALONE_PROJECT_DIR="$PROJECT/.codex/skills/autonomous-maintainer-standalone"
assert_package "$ROOT/standalone" "$STANDALONE_PROJECT_DIR"

printf 'keep me\n' > "$STANDALONE_PROJECT_DIR/user-note.txt"
mkdir "$STANDALONE_PROJECT_DIR/assets/user-drafts"
bash "$ROOT/uninstall.sh" --variant standalone --scope project --project-dir "$PROJECT" --yes > "$TMP/unexpected-file.log" 2>&1
assert_package_removed "$STANDALONE_PROJECT_DIR"
[[ -f "$STANDALONE_PROJECT_DIR/user-note.txt" ]]
[[ -d "$STANDALONE_PROJECT_DIR/assets/user-drafts" ]]
grep -Fq 'user-note.txt' "$TMP/unexpected-file.log"

bash "$ROOT/uninstall.sh" --scope project --project-dir "$PROJECT" --yes
assert_package_removed "$PROJECT_DIR"

bash "$ROOT/uninstall.sh" --variant standalone --scope user --yes
assert_package_removed "$STANDALONE_USER_DIR"

expect_failure bash "$ROOT/uninstall.sh" --scope user --yes
cmp "$TMP/local-skill" "$USER_FILE"
[[ ! -e "$USER_DIR/agents/openai.yaml" && ! -e "$USER_DIR/assets/icon.svg" ]]
# Restore the release bytes, then verify repeated uninstall is harmless.
cp "$ROOT/SKILL.md" "$USER_FILE"
bash "$ROOT/uninstall.sh" --scope user --yes
bash "$ROOT/uninstall.sh" --scope user --yes
assert_package_removed "$USER_DIR"

# Invalid scope and missing project directories must fail cleanly.
if bash "$ROOT/install.sh" --scope invalid >/dev/null 2>&1; then
  echo 'expected an unknown scope to fail' >&2
  exit 1
fi
if bash "$ROOT/install.sh" --scope project --project-dir "$TMP/no-such-dir" >/dev/null 2>&1; then
  echo 'expected a missing project directory to fail' >&2
  exit 1
fi

# Uninstall reports a missing skill without removing anything.
EMPTY_PROJECT="$TMP/empty-project"
mkdir -p "$EMPTY_PROJECT"
bash "$ROOT/uninstall.sh" --scope project --project-dir "$EMPTY_PROJECT" --yes | grep -q 'not installed'

# Uninstall dry-run preserves managed files.
DRY_UNINSTALL="$TMP/dry-uninstall-project"
mkdir -p "$DRY_UNINSTALL"
bash "$ROOT/install.sh" --scope project --project-dir "$DRY_UNINSTALL"
bash "$ROOT/uninstall.sh" --scope project --project-dir "$DRY_UNINSTALL" --dry-run
[[ -f "$DRY_UNINSTALL/.codex/skills/autonomous-maintainer/SKILL.md" ]]

# Non-interactive uninstall without --yes refuses and preserves files.
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$DRY_UNINSTALL" < /dev/null >/dev/null 2>&1; then
  echo 'expected non-interactive uninstall without --yes to fail' >&2
  exit 1
fi
[[ -f "$DRY_UNINSTALL/.codex/skills/autonomous-maintainer/SKILL.md" ]]

# An invocation table with an extra option row must fail validation.
FIXTURE_EXTRA="$TMP/fixture-extra"
mkdir -p "$FIXTURE_EXTRA/agents" "$FIXTURE_EXTRA/assets"
printf "| \`bogus_option\` | \`x\` | \`x\` |\n" > "$TMP/bogus-row"
sed '/^| .feature_policy. |/r '"$TMP/bogus-row" "$ROOT/SKILL.md" > "$FIXTURE_EXTRA/SKILL.md"
cp "$ROOT/agents/openai.yaml" "$FIXTURE_EXTRA/agents/openai.yaml"
cp "$ROOT/assets/icon.svg" "$FIXTURE_EXTRA/assets/icon.svg"
if python3 "$ROOT/scripts/validate_skill.py" "$FIXTURE_EXTRA/SKILL.md" >/dev/null 2>&1; then
  echo 'expected extra option-table row to fail validation' >&2
  exit 1
fi

# A duplicate table row must fail even if the set of option names is valid.
# shellcheck disable=SC2016 # Backticks here denote literal Markdown option syntax.
sed '/^| `mode` |/p' "$ROOT/SKILL.md" > "$FIXTURE_EXTRA/SKILL.md"
if python3 "$ROOT/scripts/validate_skill.py" "$FIXTURE_EXTRA/SKILL.md" >/dev/null 2>&1; then
  echo 'expected duplicate option-table row to fail validation' >&2
  exit 1
fi

# A SKILL.md identifying as a different skill is refused and preserved.
MISMATCH_DIR="$TMP/mismatch-project/.codex/skills/autonomous-maintainer"
mkdir -p "$MISMATCH_DIR"
sed 's/^name: autonomous-maintainer$/name: other-skill/' "$ROOT/SKILL.md" > "$MISMATCH_DIR/SKILL.md"
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/mismatch-project" --yes >/dev/null 2>&1; then
  echo 'expected mismatched skill identity to be refused' >&2
  exit 1
fi
[[ -f "$MISMATCH_DIR/SKILL.md" ]]

# A valid but edited skill remains, while independently verified files are removed.
QUOTED_DIR="$TMP/quoted-project/.codex/skills/autonomous-maintainer"
mkdir -p "$QUOTED_DIR/agents" "$QUOTED_DIR/assets"
sed 's/^name: autonomous-maintainer$/name: "autonomous-maintainer"/' "$ROOT/SKILL.md" > "$QUOTED_DIR/SKILL.md"
cp "$ROOT/agents/openai.yaml" "$QUOTED_DIR/agents/openai.yaml"
cp "$ROOT/assets/icon.svg" "$QUOTED_DIR/assets/icon.svg"
expect_failure bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/quoted-project" --yes
grep -Fxq 'name: "autonomous-maintainer"' "$QUOTED_DIR/SKILL.md"
[[ ! -e "$QUOTED_DIR/agents/openai.yaml" && ! -e "$QUOTED_DIR/assets/icon.svg" ]]

# An unclosed quoted name is refused (validator requires a matched pair).
UNCLOSED_QUOTE_DIR="$TMP/unclosed-quote-project/.codex/skills/autonomous-maintainer"
mkdir -p "$UNCLOSED_QUOTE_DIR"
sed 's/^name: autonomous-maintainer$/name: "autonomous-maintainer/' "$ROOT/SKILL.md" > "$UNCLOSED_QUOTE_DIR/SKILL.md"
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/unclosed-quote-project" --yes >/dev/null 2>&1; then
  echo 'expected unclosed quoted name to be refused' >&2
  exit 1
fi
[[ -f "$UNCLOSED_QUOTE_DIR/SKILL.md" ]]

# A document without a closing frontmatter fence is refused even when a
# name: line appears in the body. (Relies on SKILL.md's body, line 5+,
# containing no line that is exactly "---".)
UNOPENED_DIR="$TMP/unclosed-fence-project/.codex/skills/autonomous-maintainer"
mkdir -p "$UNOPENED_DIR"
{ printf -- '---\ndescription: dangling\nname: autonomous-maintainer\n'; tail -n +5 "$ROOT/SKILL.md"; } > "$UNOPENED_DIR/SKILL.md"
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/unclosed-fence-project" --yes >/dev/null 2>&1; then
  echo 'expected missing closing frontmatter fence to be refused' >&2
  exit 1
fi
[[ -f "$UNOPENED_DIR/SKILL.md" ]]

# A CRLF-written skill with the correct name is still a different file.
CRLF_DIR="$TMP/crlf-project/.codex/skills/autonomous-maintainer"
mkdir -p "$CRLF_DIR"
printf -- '---\r\nname: autonomous-maintainer\r\ndescription: x\r\n---\r\n' > "$CRLF_DIR/SKILL.md"
expect_failure bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/crlf-project" --yes
[[ -f "$CRLF_DIR/SKILL.md" ]]

# A closing fence with trailing content is refused.
DASH_EXTRA_DIR="$TMP/dash-extra-project/.codex/skills/autonomous-maintainer"
mkdir -p "$DASH_EXTRA_DIR"
printf -- '---\nname: autonomous-maintainer\n--- extra\n' > "$DASH_EXTRA_DIR/SKILL.md"
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/dash-extra-project" --yes >/dev/null 2>&1; then
  echo 'expected closing fence with trailing content to be refused' >&2
  exit 1
fi
[[ -f "$DASH_EXTRA_DIR/SKILL.md" ]]

# A UTF-8 BOM before the frontmatter is refused.
BOM_DIR="$TMP/bom-project/.codex/skills/autonomous-maintainer"
mkdir -p "$BOM_DIR"
printf -- '\xef\xbb\xbf---\nname: autonomous-maintainer\ndescription: x\n---\n' > "$BOM_DIR/SKILL.md"
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/bom-project" --yes >/dev/null 2>&1; then
  echo 'expected BOM-prefixed skill to be refused' >&2
  exit 1
fi
[[ -f "$BOM_DIR/SKILL.md" ]]

# A differently-cased skill name is refused.
UPPER_DIR="$TMP/upper-project/.codex/skills/autonomous-maintainer"
mkdir -p "$UPPER_DIR"
printf -- '---\nname: AUTONOMOUS-MAINTAINER\ndescription: x\n---\n' > "$UPPER_DIR/SKILL.md"
if bash "$ROOT/uninstall.sh" --scope project --project-dir "$TMP/upper-project" --yes >/dev/null 2>&1; then
  echo 'expected case-mismatched skill name to be refused' >&2
  exit 1
fi
[[ -f "$UPPER_DIR/SKILL.md" ]]

# A FIFO at a managed path is refused without opening or removing the pipe.
FIFO_DIR="$TMP/fifo-project/.codex/skills/autonomous-maintainer"
mkdir -p "$FIFO_DIR"
mkfifo "$FIFO_DIR/SKILL.md"
for operation in install uninstall; do
  result=0
  timeout 30 bash "$ROOT/$operation.sh" --scope project --project-dir "$TMP/fifo-project" --dry-run > "$TMP/fifo-$operation.log" 2>&1 || result=$?
  if [[ "$result" != 1 ]]; then
    printf 'expected %s to refuse a FIFO without timing out, got %s\n' "$operation" "$result" >&2
    cat "$TMP/fifo-$operation.log" >&2
    exit 1
  fi
done
[[ -p "$FIFO_DIR/SKILL.md" ]]

# Preflight covers both variants before creating either package.
PARTIAL_PROJECT="$TMP/partial-project"
mkdir -p "$PARTIAL_PROJECT/.codex/skills"
touch "$PARTIAL_PROJECT/.codex/skills/autonomous-maintainer-standalone"
if bash "$ROOT/install.sh" --variant both --scope project --project-dir "$PARTIAL_PROJECT" >/dev/null 2>&1; then
  echo 'expected --variant both to fail on a file-blocked variant' >&2
  exit 1
fi
[[ ! -e "$PARTIAL_PROJECT/.codex/skills/autonomous-maintainer" ]]
[[ -f "$PARTIAL_PROJECT/.codex/skills/autonomous-maintainer-standalone" ]]

# Corrupt release inputs are rejected by both commands before changing a package.
PACKAGE="$TMP/release-package"
MANIFEST_PROJECT="$TMP/manifest-project"
mkdir -p "$PACKAGE" "$MANIFEST_PROJECT"
cp -R "$ROOT/install.sh" "$ROOT/uninstall.sh" "$ROOT/SKILL.md" \
  "$ROOT/agents" "$ROOT/assets" "$ROOT/scripts" "$PACKAGE/"
bash "$ROOT/install.sh" --scope project --project-dir "$MANIFEST_PROJECT"
for manifest_case in missing wrong duplicate; do
  REJECTED_PROJECT="$TMP/manifest-$manifest_case"
  mkdir -p "$REJECTED_PROJECT"
  case "$manifest_case" in
    missing) awk '$2 != "./agents/openai.yaml"' "$ROOT/CHECKSUMS.txt" ;;
    wrong) awk '$2 == "./agents/openai.yaml" {$1 = sprintf("%064d ", 0)} 1' "$ROOT/CHECKSUMS.txt" ;;
    duplicate) cat "$ROOT/CHECKSUMS.txt"; awk '$2 == "./agents/openai.yaml"' "$ROOT/CHECKSUMS.txt" ;;
  esac > "$PACKAGE/CHECKSUMS.txt"
  expect_failure bash "$PACKAGE/install.sh" --scope project --project-dir "$REJECTED_PROJECT"
  [[ ! -e "$REJECTED_PROJECT/.codex" ]]
  expect_failure bash "$PACKAGE/uninstall.sh" --scope project --project-dir "$MANIFEST_PROJECT" --yes
  assert_package "$ROOT" "$MANIFEST_PROJECT/.codex/skills/autonomous-maintainer"
done

# Simulate a publish I/O failure after files from both variants are visible.
ROLLBACK_PROJECT="$TMP/rollback-project"
SHIM_DIR="$TMP/commands"
mkdir -p "$ROLLBACK_PROJECT" "$SHIM_DIR"
cat > "$SHIM_DIR/ln" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
if [[ "${2##*/}" == openai.yaml && "$3" == */autonomous-maintainer-standalone/agents/ ]]; then
  [[ -f "$ROLLBACK_SKILLS/autonomous-maintainer/assets/icon.svg" ]]
  [[ -f "$ROLLBACK_SKILLS/autonomous-maintainer-standalone/SKILL.md" ]]
  printf 'publish failed after both variants started\n' > "$ROLLBACK_MARKER"
  exit 73
fi
exec "$REAL_LN" "$@"
SH
chmod +x "$SHIM_DIR/ln"
ROLLBACK_SKILLS="$ROLLBACK_PROJECT/.codex/skills"
expect_failure env PATH="$SHIM_DIR:$PATH" REAL_LN="$(command -v ln)" \
  ROLLBACK_SKILLS="$ROLLBACK_SKILLS" ROLLBACK_MARKER="$TMP/rollback-marker" \
  bash "$ROOT/install.sh" --variant both --scope project --project-dir "$ROLLBACK_PROJECT"
[[ -f "$TMP/rollback-marker" && ! -e "$ROLLBACK_PROJECT/.codex" ]]
bash "$ROOT/install.sh" --variant both --scope project --project-dir "$ROLLBACK_PROJECT"
assert_package "$ROOT" "$ROLLBACK_SKILLS/autonomous-maintainer"
assert_package "$ROOT/standalone" "$ROLLBACK_SKILLS/autonomous-maintainer-standalone"

# A busy root prevents changes and its existing lock survives both commands.
LOCKED_PROJECT="$TMP/locked-project"
mkdir -p "$LOCKED_PROJECT"
bash "$ROOT/install.sh" --scope project --project-dir "$LOCKED_PROJECT"
LOCKED_SKILLS="$LOCKED_PROJECT/.codex/skills"
LOCKED_DIR="$LOCKED_SKILLS/autonomous-maintainer"
printf 'existing lock\n' > "$LOCKED_SKILLS/.autonomous-maintainer.lock"
expect_failure bash "$ROOT/install.sh" --variant both --scope project --project-dir "$LOCKED_PROJECT"
expect_failure bash "$ROOT/uninstall.sh" --yes --scope project --project-dir "$LOCKED_PROJECT"
[[ "$(cat "$LOCKED_SKILLS/.autonomous-maintainer.lock")" == 'existing lock' ]]
assert_package "$ROOT" "$LOCKED_DIR"
[[ ! -e "$LOCKED_SKILLS/autonomous-maintainer-standalone" ]]

# --variant both installs and uninstalls each variant in one pass.
BOTH_PROJECT="$TMP/both-project"
mkdir -p "$BOTH_PROJECT"
bash "$ROOT/install.sh" --variant both --scope project --project-dir "$BOTH_PROJECT"
assert_package "$ROOT" "$BOTH_PROJECT/.codex/skills/autonomous-maintainer"
assert_package "$ROOT/standalone" "$BOTH_PROJECT/.codex/skills/autonomous-maintainer-standalone"
BOTH_SKILL="$BOTH_PROJECT/.codex/skills/autonomous-maintainer/SKILL.md"
touch -t 200101010000 "$BOTH_SKILL"
touch -t 200201010000 "$TMP/mtime-reference"
bash "$ROOT/install.sh" --variant both --scope project --project-dir "$BOTH_PROJECT" >/dev/null
[[ "$BOTH_SKILL" -ot "$TMP/mtime-reference" ]]
# The remaining files keep their own checksum ownership when SKILL.md is missing.
rm -- "$BOTH_SKILL"
bash "$ROOT/uninstall.sh" --variant both --scope project --project-dir "$BOTH_PROJECT" --yes >/dev/null
bash "$ROOT/uninstall.sh" --variant both --scope project --project-dir "$BOTH_PROJECT" --yes >/dev/null
assert_package_removed "$BOTH_PROJECT/.codex/skills/autonomous-maintainer"
assert_package_removed "$BOTH_PROJECT/.codex/skills/autonomous-maintainer-standalone"

echo 'ok: installer smoke tests passed'
