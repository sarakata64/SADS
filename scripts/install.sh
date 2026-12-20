#!/usr/bin/env sh
# Install SADS from this source tree on Linux (or macOS).
#
# Checks the prerequisites, installs the `sads` command with uv (as an editable uv
# tool, so this directory stays the installation), builds the dashboard when Node is
# available, then initialises SADS_HOME (database, API token, shared knowledge).
#
# It never installs prerequisites for you, never changes global git settings and never
# writes a secret. Running it again is safe: it upgrades in place.
#
# Usage: sh scripts/install.sh [--no-dashboard] [--service]
#   --service  also start SADS at each logon (a systemd user unit; 'sads service')
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
BUILD_DASHBOARD=1
SERVICE=0
for arg in "$@"; do
    case "$arg" in
        --no-dashboard) BUILD_DASHBOARD=0 ;;
        --service) SERVICE=1 ;;
        -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
        *) echo "error: unknown option $arg" >&2; exit 2 ;;
    esac
done

step() { echo "==> $1"; }
fail() { echo "error: $1" >&2; exit 1; }
# version_ge A B: true when dotted version A >= B
version_ge() {
    [ "$(printf '%s\n%s\n' "$2" "$1" | sort -t. -k1,1n -k2,2n -k3,3n | head -n1)" = "$2" ]
}
version_of() { echo "$1" | grep -Eo '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -n1; }

step "Checking prerequisites"
command -v git >/dev/null 2>&1 || fail "git 2.40+ is required"
GIT_VERSION=$(version_of "$(git --version)")
version_ge "$GIT_VERSION" "2.40.0" || fail "git 2.40+ is required (found $GIT_VERSION)"
command -v uv >/dev/null 2>&1 || fail "uv is required: https://docs.astral.sh/uv/getting-started/installation/"
echo "    git $GIT_VERSION, $(uv --version)"

if [ "$BUILD_DASHBOARD" = 1 ]; then
    if ! command -v npm >/dev/null 2>&1; then
        echo "    Node.js not found: the dashboard is skipped (install Node 22+ and run again)"
        BUILD_DASHBOARD=0
    elif ! version_ge "$(version_of "$(node --version)")" "22.0.0"; then
        echo "    Node $(node --version) is too old for the dashboard (22+ needed): skipped"
        BUILD_DASHBOARD=0
    fi
fi

step "Installing the sads command (uv tool, Python 3.12)"
uv tool install --force --python 3.12 --editable "$ROOT" || fail "uv tool install failed"
BIN_DIR=$(uv tool dir --bin)
SADS="$BIN_DIR/sads"
[ -x "$SADS" ] || fail "sads was not installed in $BIN_DIR"

if [ "$BUILD_DASHBOARD" = 1 ]; then
    step "Building the dashboard"
    (cd "$ROOT/dashboard" && npm ci --no-audit --no-fund && npm run build) || fail "dashboard build failed"
fi

step "Initialising SADS_HOME"
"$SADS" init || fail "sads init failed"
"$SADS" health || fail "sads health failed"
if [ "$SERVICE" = 1 ]; then
    step "Starting SADS at each logon"
    "$SADS" service install || fail "sads service install failed"
fi

echo ""
echo "SADS is installed."
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "Add $BIN_DIR to your PATH (or run: uv tool update-shell), then open a new shell." ;;
esac
echo "Next steps:"
echo "  1. Declare your LLM providers: sads provider init-claude   (Claude Code), or copy"
echo "     configs/providers.example.yaml to <SADS_HOME>/config/providers.yaml and edit it."
echo "  2. Check one: sads provider test <id> --model <model>"
echo "  3. Start a project: sads project init <path> --template static-web"
echo "     (or register an existing repository: sads project add <path>)"
echo "  4. Start everything and open the dashboard: sads up"
echo "  If something does not progress: sads doctor"
