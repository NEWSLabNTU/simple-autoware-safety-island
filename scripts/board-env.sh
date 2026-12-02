#!/usr/bin/env bash
# Source me: a Zephyr build environment, resolved from the nros store.
#
#   source scripts/board-env.sh <nano-ros-sdk-root> [<zephyr-line>]
#
# <nano-ros-sdk-root> is the SDK root the island's nros CLI names
# (scripts/nros-cli.sh: `nros locate nano-ros`), and the CLI is that one
# ($NROS_CLI, else `nros` on PATH).
#
# <zephyr-line> is 4.4 (default: the MR-CANHUBK344 board) or 3.7 (the LTS line
# the native_sim island runs on). Exports ZEPHYR_BASE (through the workspace's
# own zephyr/zephyr-env.sh), ZEPHYR_SDK_INSTALL_DIR and ZEPHYR_TOOLCHAIN_VARIANT,
# puts the workspace's py3.12 venv first on PATH when the line has one (4.4 needs
# python >= 3.12 for find_package(Python3)), and sets ISLAND_ZEPHYR_WS.
#
# Every path here is ASKED, never constructed:
#
#   workspace  nano-ros's one resolver, scripts/lib/zephyr-workspace.sh
#              (RFC-0095 D4): $NROS_ZEPHYR_WORKSPACE, then the store
#              ($NROS_STORE/workspaces/zephyr/<line>), then the checkout arm.
#   SDK        the version the Zephyr tree itself states (zephyr/SDK_VERSION),
#              mapped to its nros-sdk-index.toml entry by scripts/zephyr-sdk-tool.sh,
#              and located with `nros sdk-path --require`.
#
# The workspace's generated env.sh is deliberately NOT sourced. It names the SDK
# by the path setup.sh installed it at, which is inside whichever nano-ros
# checkout ran the setup (nano-ros issue 1254) -- this island's board builds
# compiled with a sibling clone's SDK for weeks because of it, and nothing said so.

_island_zephyr_env() {
    local root="${1:?usage: source scripts/board-env.sh <nano-ros-root> [<zephyr-line>]}"
    local line="${2:-4.4}"
    local index="$root/nros-sdk-index.toml"
    local lib="$root/scripts/lib/zephyr-workspace.sh"
    local here nros ws tool sdk_ver prefix sdk
    here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

    # The island's one CLI (scripts/nros-cli.sh), the one whose SDK root is
    # $root: a CLI from another tree emits codegen for a different runtime
    # (nano-ros RFC-0090). `just doctor` holds it to nros-toolchain.toml.
    if ! nros="$("$here/nros-cli.sh" cli)"; then
        return 1
    fi
    if [ ! -d "$root/cmake" ]; then
        echo "board-env: '$root' is not a nano-ros SDK root (scripts/nros-cli.sh root)" >&2
        return 1
    fi

    ws="${NROS_ZEPHYR_WORKSPACE:-$("$lib" --version "$line" resolve)}"
    if [ -z "$ws" ] || [ ! -d "$ws/zephyr" ]; then
        echo "board-env: no Zephyr $line workspace (default: $("$lib" --version "$line" default))" >&2
        [ "$line" = 4.4 ] && echo "board-env:   provision it: just board-setup" >&2
        [ "$line" = 3.7 ] && echo "board-env:   provision it: just zephyr-setup" >&2
        return 1
    fi

    # Which index entry: the one whose version the Zephyr tree asks for.
    read -r tool sdk_ver < <("$here/zephyr-sdk-tool.sh" "$root" "$ws") || true
    if [ -z "${tool:-}" ]; then
        # zephyr-sdk-tool.sh says why on stderr when it knows; this line is for
        # when it does not (it once died silently on an EPIPE, phase9-U2).
        echo "board-env: no Zephyr SDK entry resolved for $ws (scripts/zephyr-sdk-tool.sh)" >&2
        return 1
    fi
    if ! prefix="$("$nros" sdk-path "$tool" --require --index "$index" 2>/dev/null)"; then
        echo "board-env: Zephyr SDK $sdk_ver ($tool) is not in the store" >&2
        echo "board-env:   provision it: just board-setup / just zephyr-setup" >&2
        return 1
    fi
    # The tarball carries a top-level zephyr-sdk-<ver>/ and is unpacked without
    # --strip-components, so the SDK root sits one level below the store
    # prefix. `nros sdk-path` has returned BOTH levels across pins: at
    # f0d191c98 it gave the store prefix and this script appended the
    # directory, and by 5e09e377a it returns the SDK root itself, which turned
    # the append into `.../zephyr-sdk-1.0.1/zephyr-sdk-1.0.1` and reported a
    # provisioned SDK as "unpacked but its installer never ran".
    #
    # Accept either shape rather than pick a side. Which one `sdk-path` OUGHT
    # to return is nano-ros's call, and a consumer that survives both does not
    # have to be right about it to keep working.
    sdk="$prefix/zephyr-sdk-$sdk_ver"
    if [ "$(basename "$prefix")" = "zephyr-sdk-$sdk_ver" ]; then
        sdk="$prefix"
    fi
    # `nros setup --tool` unpacks the bundle; the SDK's own installer fetches the
    # toolchains. 0.16.x keeps them at the top level, 1.x under gnu/.
    if ! compgen -G "$sdk/*-zephyr-*" >/dev/null && ! compgen -G "$sdk/gnu/*-zephyr-*" >/dev/null; then
        echo "board-env: $sdk is unpacked but its installer never ran (no toolchains)" >&2
        echo "board-env:   provision it: just board-setup / just zephyr-setup" >&2
        return 1
    fi

    # shellcheck disable=SC1091
    source "$ws/zephyr/zephyr-env.sh"
    export ZEPHYR_SDK_INSTALL_DIR="$sdk"
    export ZEPHYR_TOOLCHAIN_VARIANT=zephyr
    # The island's CLI, first on PATH. nano-ros's Zephyr cmake calls `nros`
    # by name -- board facts, codegen, and `nros sdk-path` to find the store's
    # Cyclone idlc -- and a configure outside direnv found none of them ("no
    # nros CLI", then "host Cyclone idlc not found"). Its own directory, not
    # whichever `nros` PATH held first.
    export PATH="$(dirname "$nros"):$PATH"
    export NROS_CLI="$nros"
    # A value inherited from a shell that sourced some nano-ros checkout's
    # activate.sh would name another tree to cmake (nano_ros_ROOT wins over
    # every hint) and to the CLI (NROS_REPO_DIR).
    export nano_ros_ROOT="$root"
    unset NROS_REPO_DIR NANO_ROS_ROOT
    if [ -d "$ws/.venv312/bin" ]; then
        export PATH="$ws/.venv312/bin:$PATH"
    fi
    export ISLAND_ZEPHYR_WS="$ws"
    # ROS 2 Humble, for the message packages the image generates that are not
    # in src/ (builtin_interfaces, std_msgs, geometry_msgs: AMENT_PREFIX_PATH).
    # nano-ros issue 2278 (pin ac23c0155b) stopped a plain west configure from
    # falling back to nano-ros's bundled copies: with no ROS sourced it refuses
    # ("the message package `builtin_interfaces` is on neither
    # NROS_INTERFACE_SEARCH_PATH nor AMENT_PREFIX_PATH"). Sourced HERE, not in
    # one recipe, because every west command of these recipes can configure:
    # board-build, and also `west flash` and board-size, whose rebuild re-runs
    # cmake when an input changed. setup.bash is not `set -u` clean.
    if [ -f /opt/ros/humble/setup.bash ]; then
        local had_u=0
        case $- in *u*) had_u=1; set +u;; esac
        # shellcheck disable=SC1091
        source /opt/ros/humble/setup.bash
        if [ "$had_u" = 1 ]; then set -u; fi
    else
        echo "board-env: no /opt/ros/humble/setup.bash; a configure will refuse the messages src/ does not hold (nano-ros issue 2278)" >&2
    fi
}

_island_zephyr_env "$@"
