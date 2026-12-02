#!/usr/bin/env bash
# Which nano-ros this island builds with. The island is a nano-ros USER
# PROJECT: it vendors no nano-ros tree. The `nros` CLI is installed outside
# this repository and the SDK root (the library sources, the cmake package,
# the Zephyr module, nano-ros's helper scripts) is the one that CLI names.
#
#   source scripts/nros-cli.sh        exports NROS_CLI and NROS_SDK_ROOT,
#                                     and puts the CLI's directory first on PATH
#   scripts/nros-cli.sh cli           prints the CLI path
#   scripts/nros-cli.sh root          prints the SDK root (`nros locate nano-ros`)
#
# The CLI: $NROS_CLI when set (a path to an `nros` binary), else the `nros` on
# PATH. Which one it must be is nros-toolchain.toml's business:
# scripts/check-nros.sh (`just doctor`) compares the two.
#
#   release pin   install it:  curl -fsSL https://raw.githubusercontent.com/NEWSLabNTU/nano-ros/main/scripts/install.sh \
#                                  | sh -s -- --version <version>
#                 (~/.nros/bin/nros then dispatches to the pinned release)
#   commit pin    build that commit OUTSIDE this repository and name its CLI:
#                   git clone https://github.com/NEWSLabNTU/nano-ros <dir>
#                   git -C <dir> checkout <rev> && <dir>/scripts/bootstrap.sh --no-prompt
#                   export NROS_CLI=<dir>/packages/cli/target/release/nros
#                 (or let a launcher that knows commit pins fetch it into
#                 ~/.nros/toolchains/git-<rev>)
#
# Inherited nano-ros variables are dropped first. A shell that once sourced a
# nano-ros checkout's activate.sh still exports NROS_REPO_DIR and
# nano_ros_ROOT, and cmake honours nano_ros_ROOT over everything this island
# passes it -- the two halves of one build then come from two trees.

_island_nros_cli() {
    local cli="${NROS_CLI:-}"
    if [ -z "$cli" ]; then
        cli="$(command -v nros 2>/dev/null || true)"
    fi
    if [ -z "$cli" ] || [ ! -x "$cli" ]; then
        echo "nros-cli: no nros CLI (NROS_CLI unset and no nros on PATH) -- see scripts/nros-cli.sh" >&2
        return 1
    fi
    printf '%s\n' "$cli"
}

_island_nros_root() {
    local cli root
    cli="$(_island_nros_cli)" || return 1
    if ! root="$(env -u NROS_REPO_DIR -u NANO_ROS_ROOT -u nano_ros_ROOT "$cli" locate nano-ros 2>/dev/null)" \
        || [ -z "$root" ] || [ ! -d "$root/cmake" ]; then
        echo "nros-cli: $cli names no nano-ros SDK root (nros locate nano-ros: '${root:-}')" >&2
        return 1
    fi
    printf '%s\n' "$root"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    case "${1:-}" in
        cli) _island_nros_cli ;;
        root) _island_nros_root ;;
        *) echo "usage: scripts/nros-cli.sh cli|root   (or source it)" >&2; exit 2 ;;
    esac
    exit $?
fi

unset NANO_ROS_ROOT nano_ros_ROOT NROS_REPO_DIR
if NROS_CLI="$(_island_nros_cli)" && NROS_SDK_ROOT="$(_island_nros_root)"; then
    export NROS_CLI NROS_SDK_ROOT
    case "$PATH" in
        "$(dirname "$NROS_CLI")":*) ;;
        *) PATH="$(dirname "$NROS_CLI"):$PATH"; export PATH ;;
    esac
else
    unset NROS_CLI NROS_SDK_ROOT
    false
fi
