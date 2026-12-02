#!/usr/bin/env bash
# Print the nros-sdk-index.toml entry for the Zephyr SDK a workspace asks for.
#
#   scripts/zephyr-sdk-tool.sh <nano-ros-sdk-root> <zephyr-workspace>
#
# prints `<tool> <version>`, e.g. `zephyr-sdk-1-0-1 1.0.1`.
#
# The SDK is a per-LINE fact the Zephyr tree states in zephyr/SDK_VERSION, and
# FindZephyr-sdk.cmake refuses anything older. The index does not name its
# entries by one rule (0.16.8 is `zephyr-sdk`, 1.0.1 is `zephyr-sdk-1-0-1`), so
# this finds the entry whose VERSION matches rather than composing a name.
set -euo pipefail

root="${1:?usage: zephyr-sdk-tool.sh <nano-ros-sdk-root> <zephyr-workspace>}"
ws="${2:?usage: zephyr-sdk-tool.sh <nano-ros-sdk-root> <zephyr-workspace>}"
# The island's CLI (scripts/nros-cli.sh), the one whose SDK root is $root.
nros="$("$(dirname "$0")/nros-cli.sh" cli)"
index="$root/nros-sdk-index.toml"

if [ ! -f "$ws/zephyr/SDK_VERSION" ]; then
    echo "zephyr-sdk-tool: $ws/zephyr/SDK_VERSION missing -- not a Zephyr workspace" >&2
    exit 1
fi
ver="$(tr -d '[:space:]' < "$ws/zephyr/SDK_VERSION")"
# Read the whole list before matching (phase9-U2). This used to pipe the
# list into an awk that exited on the first match: under pipefail, when awk
# was gone before nros wrote its last lines, nros panicked on EPIPE ("failed
# printing to stdout: Broken pipe"), the assignment failed, set -e exited 1,
# and board-env.sh returned 1 with nothing printed. About 1 run in 100
# (2 of 200 measured), so `just board-build` (which sources board-env.sh
# twice, the second time in board-size) exited 1 now and then on a good image.
list="$("$nros" setup --list --index "$index")"
tool="$(printf '%s\n' "$list" \
    | awk -v v="$ver" '!found && $1 == "[tool]" && $2 ~ /^zephyr-sdk/ && $3 == v { print $2; found = 1 }')"
if [ -z "$tool" ]; then
    echo "zephyr-sdk-tool: $ws/zephyr/SDK_VERSION asks for Zephyr SDK $ver," >&2
    echo "zephyr-sdk-tool:   and $index pins no zephyr-sdk entry at that version" >&2
    exit 1
fi
printf '%s %s\n' "$tool" "$ver"
