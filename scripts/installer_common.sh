#!/usr/bin/env bash
# Shared by install.sh and uninstall.sh.

MANAGED_FILES=(SKILL.md agents/openai.yaml assets/icon.svg)
SOURCE_FILES=() TARGET_FILES=() EXPECTED_HASHES=()
CREATED_DIRS=() STAGED_FILES=() PUBLISH_ATTEMPTS=()
STAGE_DIR=""
LOCK_PATH=""

usage() {
  printf 'Usage: ./%s.sh [options]\n\n' "$OPERATION"
  cat <<'USAGE'
Options:
  --variant omx|standalone|both
                         Skill variant (default: omx)
  --scope user|project   Installation scope (default: user)
  --project-dir PATH     Target directory for project scope (default: current directory)
  --dry-run              Print actions without changing files
  -h, --help             Show this help
USAGE
  if [[ "$OPERATION" == install ]]; then
    printf '  --force                Deprecated; ownership checks still apply\n'
  else
    printf '  --yes                  Do not prompt for confirmation\n'
  fi
}

error() {
  printf 'error: %s\n' "$*" >&2
  return 1
}

fail() {
  error "$@" || exit 1
}

normalize_path() {
  local path="$1" part normalized=""
  local -a components
  case "$path" in
    *$'\n'*|*$'\r'*|*\\*) error "unsupported installation path: $path"; return 1 ;;
    /*) ;;
    *) path="$(pwd -P)/$path" ;;
  esac
  IFS=/ read -r -a components <<< "$path"
  for part in "${components[@]}"; do
    case "$part" in
      ""|.) ;;
      ..) error "parent traversal is not allowed in an installation path: $path"; return 1 ;;
      *) normalized+="/$part" ;;
    esac
  done
  printf '%s\n' "${normalized:-/}"
}

check_directory_chain() {
  local path="$1" create="${2:-0}" part current=""
  local -a components
  IFS=/ read -r -a components <<< "$path"
  for part in "${components[@]}"; do
    [[ -n "$part" ]] || continue
    current+="/$part"
    if [[ -L "$current" ]]; then
      error "refusing symbolic-link directory: $current"
      return 1
    fi
    if [[ -d "$current" ]]; then
      continue
    fi
    if [[ -e "$current" ]]; then
      error "expected a directory: $current"
      return 1
    fi
    if (( create )); then
      if mkdir -- "$current"; then
        CREATED_DIRS+=("$current")
      elif [[ -L "$current" || ! -d "$current" ]]; then
        return 1
      fi
    fi
  done
}

file_hash() {
  local digest
  digest=$("${HASH_COMMAND[@]}" < "$1") || return 1
  printf '%s\n' "${digest%% *}"
}

load_package() {
  local manifest="$SCRIPT_DIR/CHECKSUMS.txt"
  local pattern='^([0-9a-f]{64})  \./([A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*)$'
  local line rel hash source_prefix skill_name variant source index validator_hash=""
  local seen='|' LC_ALL=C

  [[ -f "$manifest" && ! -L "$manifest" ]] || fail "missing or unsafe manifest: $manifest"
  if command -v sha256sum >/dev/null 2>&1; then
    HASH_COMMAND=(sha256sum)
  elif command -v shasum >/dev/null 2>&1; then
    HASH_COMMAND=(shasum -a 256)
  else
    fail "SHA-256 verification requires sha256sum or shasum"
  fi

  for variant in "${VARIANTS[@]}"; do
    if [[ "$variant" == standalone ]]; then
      source_prefix=standalone/
      skill_name=autonomous-maintainer-standalone
    else
      source_prefix=""
      skill_name=autonomous-maintainer
    fi
    for rel in "${MANAGED_FILES[@]}"; do
      SOURCE_FILES+=("$source_prefix$rel")
      TARGET_FILES+=("$TARGET_ROOT/$skill_name/$rel")
      EXPECTED_HASHES+=("")
    done
  done

  # Bash read normally discards NUL bytes, so reject them before parsing.
  if IFS= read -r -d '' line < "$manifest"; then
    fail "NUL byte in CHECKSUMS.txt"
  fi
  [[ -n "$line" ]] || fail "empty or unreadable CHECKSUMS.txt"

  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ "$line" =~ $pattern ]] || fail "malformed entry in CHECKSUMS.txt"
    hash="${BASH_REMATCH[1]}"
    rel="${BASH_REMATCH[2]}"
    case "/$rel/" in
      */../*|*/./*|/CHECKSUMS.txt/) fail "unsafe entry in CHECKSUMS.txt: $rel" ;;
    esac
    [[ "$seen" != *"|$rel|"* ]] || fail "duplicate entry in CHECKSUMS.txt: $rel"
    seen+="$rel|"
    if [[ "$rel" == scripts/validate_skill.py ]]; then validator_hash="$hash"; fi
    for index in "${!SOURCE_FILES[@]}"; do
      if [[ "${SOURCE_FILES[index]}" == "$rel" ]]; then
        EXPECTED_HASHES[index]="$hash"
      fi
    done
  done < "$manifest"

  for index in "${!SOURCE_FILES[@]}"; do
    rel="${SOURCE_FILES[index]}"
    source="$SCRIPT_DIR/$rel"
    [[ -n "${EXPECTED_HASHES[index]}" ]] || fail "missing entry in CHECKSUMS.txt: $rel"
    check_directory_chain "${source%/*}"
    [[ -f "$source" && ! -L "$source" ]] || fail "missing or unsafe package file: $source"
    hash="$(file_hash "$source")" || fail "cannot verify package file: $source"
    [[ "$hash" == "${EXPECTED_HASHES[index]}" ]] || fail "package checksum mismatch: $rel"
  done

  if [[ "$OPERATION" == install ]]; then
    if command -v python3 >/dev/null 2>&1; then
      local validator="$SCRIPT_DIR/scripts/validate_skill.py"
      check_directory_chain "${validator%/*}"
      [[ -n "$validator_hash" && -f "$validator" && ! -L "$validator" ]] ||
        fail "missing or unsafe structural validator"
      hash="$(file_hash "$validator")" || fail "cannot verify structural validator"
      [[ "$hash" == "$validator_hash" ]] || fail "package checksum mismatch: scripts/validate_skill.py"
      for rel in "${SOURCE_FILES[@]}"; do
        if [[ "${rel##*/}" == SKILL.md ]]; then
          python3 "$validator" "$SCRIPT_DIR/$rel"
        fi
      done
    else
      printf 'warning: python3 not found; skipping structural validation\n' >&2
    fi
  fi
}

report_unmanaged() (
  local directory="$1" allowed="$2" entry
  shopt -s nullglob dotglob
  for entry in "$directory"/*; do
    case "/$allowed/" in
      *"/${entry##*/}/"*) ;;
      *) printf 'preserved unmanaged path: %s\n' "$entry" ;;
    esac
  done
)

plan_targets() {
  local report="$1" index target parent hash
  PLANNED=()
  HAS_CONFLICT=0
  check_directory_chain "$TARGET_ROOT"
  for index in "${!TARGET_FILES[@]}"; do
    target="${TARGET_FILES[index]}"
    parent="${target%/*}"
    check_directory_chain "$parent"
    [[ ! -L "$target" ]] || fail "refusing symbolic-link managed path: $target"

    if [[ ! -e "$target" ]]; then
      if [[ "$OPERATION" == install ]]; then PLANNED+=("$index"); fi
    elif [[ -f "$target" ]] && hash="$(file_hash "$target")" &&
         [[ "$hash" == "${EXPECTED_HASHES[index]}" ]]; then
      if [[ "$OPERATION" == uninstall ]]; then PLANNED+=("$index"); fi
    else
      HAS_CONFLICT=1
      printf 'preserved unverified managed path: %s\n' "$target" >&2
    fi
  done

  if (( report )); then
    for index in "${!TARGET_FILES[@]}"; do
      target="${TARGET_FILES[index]}"
      case "${SOURCE_FILES[index]}" in
        */SKILL.md|SKILL.md) report_unmanaged "${target%/*}" SKILL.md/agents/assets ;;
        */agents/openai.yaml|agents/openai.yaml) report_unmanaged "${target%/*}" openai.yaml ;;
        */assets/icon.svg|assets/icon.svg) report_unmanaged "${target%/*}" icon.svg ;;
      esac
    done
  fi
  if [[ "$OPERATION" == install ]] && (( HAS_CONFLICT )); then
    fail "installation blocked by unverified files"
  fi
}

cleanup() {
  local status=$? index target staged hash i directory
  trap - EXIT
  trap '' HUP INT TERM
  set +e

  if (( status != 0 )) && [[ "$OPERATION" == install ]]; then
    for index in "${PUBLISH_ATTEMPTS[@]+"${PUBLISH_ATTEMPTS[@]}"}"; do
      target="${TARGET_FILES[index]}"
      staged="$STAGE_DIR/${SOURCE_FILES[index]}"
      if check_directory_chain "${target%/*}" && [[ ! -L "$target" && -f "$target" && "$target" -ef "$staged" ]]; then
        if hash="$(file_hash "$target")" && [[ "$hash" == "${EXPECTED_HASHES[index]}" ]]; then
          rm -f -- "$target" || printf 'warning: rollback could not remove: %s\n' "$target" >&2
        else
          printf 'warning: rollback preserved changed file: %s\n' "$target" >&2
        fi
      fi
    done
  fi

  for staged in "${STAGED_FILES[@]+"${STAGED_FILES[@]}"}"; do
    if ! check_directory_chain "${staged%/*}" || ! rm -f -- "$staged"; then
      printf 'warning: could not clean up staged file: %s\n' "$staged" >&2
      status=1
    fi
  done
  for ((i=${#CREATED_DIRS[@]} - 1; i >= 0; i--)); do
    directory="${CREATED_DIRS[i]}"
    if [[ -n "$STAGE_DIR" && "$directory" == "$STAGE_DIR/"* ]]; then
      if ! check_directory_chain "${directory%/*}" || ! rmdir -- "$directory"; then
        printf 'warning: could not clean up transaction directory: %s\n' "$directory" >&2
        status=1
      fi
    elif (( status != 0 )) && [[ "$directory" == "$TARGET_ROOT/"* ]] &&
         check_directory_chain "$(dirname -- "$directory")"; then
      rmdir -- "$directory" 2>/dev/null || true
    fi
  done

  if [[ -n "$STAGE_DIR" ]] && check_directory_chain "$STAGE_DIR"; then
    local lock_source="$STAGE_DIR/.autonomous-maintainer.lock"
    if [[ -n "$LOCK_PATH" && ! -L "$LOCK_PATH" && "$LOCK_PATH" -ef "$lock_source" ]]; then
      rm -- "$LOCK_PATH" || status=1
    fi
    rm -f -- "$lock_source" || status=1
    rmdir -- "$STAGE_DIR" || status=1
  fi
  if (( status != 0 )); then
    for ((i=${#CREATED_DIRS[@]} - 1; i >= 0; i--)); do
      directory="${CREATED_DIRS[i]}"
      if [[ "$TARGET_ROOT" == "$directory" || "$TARGET_ROOT" == "$directory/"* ]] &&
         check_directory_chain "$(dirname -- "$directory")"; then
        rmdir -- "$directory" 2>/dev/null || true
      fi
    done
  fi
  exit "$status"
}

acquire_lock() {
  local lock="$TARGET_ROOT/.autonomous-maintainer.lock"
  trap cleanup EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  check_directory_chain "$TARGET_ROOT" 1
  STAGE_DIR="$(mktemp -d "$TARGET_ROOT/.autonomous-maintainer.stage.XXXXXX")"
  (umask 077 && : > "$STAGE_DIR/.autonomous-maintainer.lock")
  LOCK_PATH="$lock"
  if ! ln -- "$STAGE_DIR/.autonomous-maintainer.lock" "$TARGET_ROOT/"; then
    fail "cannot acquire installation lock: $lock"
  fi
}

install_files() {
  local index staged hash target
  # Stage on the destination filesystem before publishing any package file.
  for index in "${PLANNED[@]+"${PLANNED[@]}"}"; do
    staged="$STAGE_DIR/${SOURCE_FILES[index]}"
    check_directory_chain "${staged%/*}" 1
    STAGED_FILES+=("$staged")
    cp -- "$SCRIPT_DIR/${SOURCE_FILES[index]}" "$staged"
    chmod 0644 "$staged"
    hash="$(file_hash "$staged")"
    [[ "$hash" == "${EXPECTED_HASHES[index]}" ]] || fail "staged checksum mismatch: ${SOURCE_FILES[index]}"
  done

  for index in "${PLANNED[@]+"${PLANNED[@]}"}"; do
    target="${TARGET_FILES[index]}"
    staged="$STAGE_DIR/${SOURCE_FILES[index]}"
    check_directory_chain "${target%/*}" 1
    PUBLISH_ATTEMPTS+=("$index")
    # With a directory operand, ln takes the fixed basename from the staged file.
    # This atomically publishes a new entry without replacing an existing file.
    ln -- "$staged" "${target%/*}/"
    hash="$(file_hash "$target")"
    [[ "$hash" == "${EXPECTED_HASHES[index]}" ]] || fail "post-install checksum mismatch: $target"
    printf 'installed: %s\n' "$target"
  done
}

uninstall_files() {
  local index target hash
  for index in "${PLANNED[@]+"${PLANNED[@]}"}"; do
    target="${TARGET_FILES[index]}"
    check_directory_chain "${target%/*}"
    if [[ -L "$target" || ! -f "$target" ]] || ! hash="$(file_hash "$target")" ||
       [[ "$hash" != "${EXPECTED_HASHES[index]}" ]]; then
      printf 'preserved unverified managed path: %s\n' "$target" >&2
      HAS_CONFLICT=1
      continue
    fi
    if rm -f -- "$target"; then
      printf 'removed: %s\n' "$target"
    else
      HAS_CONFLICT=1
    fi
  done
}

run_installer() {
  OPERATION="$1"
  shift
  local variant=omx scope=user project_dir="" dry_run=0 yes=0 root index answer
  while (($#)); do
    case "$1" in
      --variant|--scope|--project-dir)
        (($# >= 2)) || fail "$1 requires a value"
        case "$1" in
          --variant) variant="$2" ;;
          --scope) scope="$2" ;;
          --project-dir) project_dir="$2" ;;
        esac
        shift 2
        ;;
      --force)
        [[ "$OPERATION" == install ]] || fail "unknown option: $1"
        printf 'warning: --force is deprecated; ownership checks still apply\n' >&2
        shift
        ;;
      --yes)
        [[ "$OPERATION" == uninstall ]] || fail "unknown option: $1"
        yes=1
        shift
        ;;
      --dry-run) dry_run=1; shift ;;
      -h|--help) usage; return 0 ;;
      *) fail "unknown option: $1" ;;
    esac
  done

  case "$variant" in
    omx|standalone) VARIANTS=("$variant") ;;
    both) VARIANTS=(omx standalone) ;;
    *) fail "--variant must be omx, standalone, or both" ;;
  esac
  case "$scope" in
    user) root="$(normalize_path "${CODEX_HOME:-$HOME/.codex}/skills")" ;;
    project)
      root="$(normalize_path "${project_dir:-$(pwd -P)}")"
      check_directory_chain "$root"
      [[ -d "$root" ]] || fail "project directory does not exist: $root"
      root="${root%/}/.codex/skills"
      ;;
    *) fail "--scope must be user or project" ;;
  esac
  TARGET_ROOT="$root"
  load_package
  plan_targets 1

  if [[ -z "${PLANNED[0]+planned}" ]]; then
    if (( HAS_CONFLICT )); then return 1; fi
    if [[ "$OPERATION" == install ]]; then
      printf 'already installed and up to date\n'
    else
      printf 'not installed: %s\n' "$TARGET_ROOT"
    fi
    return 0
  fi
  if (( dry_run )); then
    for index in "${PLANNED[@]}"; do
      printf 'dry-run: would %s %s\n' "$OPERATION" "${TARGET_FILES[index]}"
    done
    return "$HAS_CONFLICT"
  fi
  if [[ "$OPERATION" == uninstall ]] && (( ! yes )); then
    [[ -t 0 ]] || fail "confirmation required in non-interactive mode; pass --yes"
    read -r -p "Remove verified skill package files under $TARGET_ROOT? [y/N] " answer
    if [[ "$answer" != y && "$answer" != Y ]]; then
      printf 'cancelled\n'
      return "$HAS_CONFLICT"
    fi
  fi

  acquire_lock
  # Another invocation can finish between the initial plan and acquiring the lock.
  plan_targets 0
  if [[ "$OPERATION" == install ]]; then
    install_files
    if [[ -n "${PLANNED[0]+planned}" ]]; then
      printf 'next: start a new Codex session and inspect available skills\n'
    fi
  else
    uninstall_files
  fi
  return "$HAS_CONFLICT"
}
