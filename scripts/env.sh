#!/usr/bin/env bash
# Source me: the environment the island's host-side recipes run in.
#
#   source scripts/env.sh
#
# ONE spelling, read by two consumers: `.envrc` (an interactive shell, through
# direnv) and the recipes that run the island on the host (`trace-native`,
# `scripts/ienv.sh`), which source it themselves. The recipes used to ASSUME direnv had run. A shell it
# never touched -- CI, a script, an agent, or a checkout whose .envrc was not
# `direnv allow`ed -- reached `play_launch launch` with no Autoware on
# AMENT_PREFIX_PATH and died on "Package 'autoware_launch' not found".
#
# Plain bash only: no direnv stdlib (watch_file, PATH_add), so both consumers
# can source it. Not `set -e`/`set -u` safe by design -- the ROS and Autoware
# setup scripts it sources are neither, so source it BEFORE `set -e`.
#
# Prerequisites, checked (not installed) here:
#   * ROS 2 Humble          /opt/ros/humble
#   * Autoware 1.5.0        /opt/autoware/1.5.0        (planning_simulator)
#   * nano-ros toolchain    $NROS_CLI or nros on PATH  (nros-toolchain.toml's pin;
#                                                       scripts/nros-cli.sh)
#   * play_launch on PATH   installed by `just setup`  (>= 0.33.0, the CI pin)
# Anything missing is reported; `just doctor` gives the same verdict on demand.

_island_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# RViz has to land somewhere -- the demo box runs TurboVNC on :1 (`vncserver :1`).
export VNC_DISPLAY="${VNC_DISPLAY:-:1}"
export DISPLAY="${DISPLAY:-$VNC_DISPLAY}"

# -- ROS 2 -------------------------------------------------------------------
if [ -f /opt/ros/humble/setup.bash ]; then
    source /opt/ros/humble/setup.bash
else
    echo "env: MISSING ROS 2 Humble (/opt/ros/humble) -- the demo needs it" >&2
fi

# -- Autoware (host install; provides planning_simulator + its msgs) ----------
if [ -f /opt/autoware/1.5.0/setup.bash ]; then
    source /opt/autoware/1.5.0/setup.bash >/dev/null 2>&1
else
    echo 'env: MISSING Autoware 1.5.0 (/opt/autoware/1.5.0) -- the sim recipes will fail' >&2
fi

# -- play_launch (runs Autoware; installed by `just setup`) ------------------
# pip installs land in ~/.local/bin, which is not always on PATH.
case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) [ -d "$HOME/.local/bin" ] && export PATH="$HOME/.local/bin:$PATH" ;;
esac

# -- nano-ros (nros CLI, SDK root) -------------------------------------------
#
# The island is a nano-ros user project: no vendored tree, no activate.sh.
# scripts/nros-cli.sh resolves the CLI ($NROS_CLI, else `nros` on PATH), puts
# its directory first on PATH, exports NROS_SDK_ROOT (`nros locate nano-ros`)
# and drops the variables a nano-ros checkout's activate.sh leaves behind
# (NROS_REPO_DIR, nano_ros_ROOT): inherited, they name another tree to the CLI
# and to cmake. `just doctor` checks the CLI against nros-toolchain.toml.
if source "$_island_root/scripts/nros-cli.sh"; then
    export nano_ros_ROOT="$NROS_SDK_ROOT"
else
    echo "env: MISSING the nros CLI nros-toolchain.toml pins (see scripts/nros-cli.sh)" >&2
fi

# The island links the nano-ros SDK CycloneDDS, never the ROS one (a sourced
# ROS env otherwise shadows the SDK lib at runtime -- porting-notes env entry).
export NROS_CYCLONEDDS_HOME="${NROS_CYCLONEDDS_HOME:-$HOME/.nros/sdk/cyclonedds/0.10.5-nros1}"

# -- Graph env (one domain) ---------------------------------------------------
# Autoware's domain and RMW for the native and native_sim islands. The
# ZEPHYR island's Cyclone profile is compiled in (the justfile note on it);
# the shared host profile of the retired legacy demo (demo/cyclonedds.xml,
# phase 14) is gone, so a host participant uses Cyclone's defaults.
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=10

unset _island_root
