#!/usr/bin/env bash
# Load variables from the repo's .env into the current shell.
# Usage (from anywhere):  source scripts/load-env.sh
# Works in bash and zsh. Must be sourced, otherwise the variables
# would disappear when the script's own process exits.

# Refuse to run as a normal command.
(return 0 2>/dev/null) || {
  echo "This script must be sourced:  source scripts/load-env.sh" >&2
  exit 1
}

# Find this script's folder in bash or zsh, then the repo root one level up.
if [ -n "${BASH_SOURCE[0]:-}" ]; then
  _script_path="${BASH_SOURCE[0]}"
elif [ -n "${ZSH_VERSION:-}" ]; then
  _script_path="${(%):-%x}"
else
  _script_path="$0"
fi
_repo_root="$(cd "$(dirname "$_script_path")/.." && pwd)"
_env_file="${ENV_FILE:-$_repo_root/.env}"

if [ ! -f "$_env_file" ]; then
  echo ".env not found at $_env_file. Copy .env.example to .env first." >&2
  return 1
fi

while IFS= read -r _line || [ -n "$_line" ]; do
  _line="${_line%$'\r'}"                       # strip Windows line ending
  _line="${_line#"${_line%%[![:space:]]*}"}"   # trim leading whitespace

  case "$_line" in ''|\#*) continue ;; esac    # skip blanks and comments
  case "$_line" in *=*) ;; *) continue ;; esac # skip lines without '='

  _key="${_line%%=*}"
  _value="${_line#*=}"

  _key="${_key//[[:space:]]/}"
  case "$_key" in ''|*[!A-Za-z0-9_]*) continue ;; esac   # valid names only

  # Remove matching surrounding quotes, if any.
  case "$_value" in
    \"*\") _value="${_value#\"}"; _value="${_value%\"}" ;;
    \'*\') _value="${_value#\'}"; _value="${_value%\'}" ;;
  esac

  export "$_key=$_value"
done < "$_env_file"

unset _script_path _repo_root _env_file _line _key _value
echo "Loaded environment from .env" >&2