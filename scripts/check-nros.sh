#!/usr/bin/env bash
# Is the nros CLI this island resolves the toolchain nros-toolchain.toml pins?
# Called by `just doctor`; prints one line per finding with the command that
# fixes it, exits 1 on any FAIL.
#
#   scripts/check-nros.sh
#
# The CLI is the one scripts/nros-cli.sh resolves ($NROS_CLI, else `nros` on
# PATH). Against the pin:
#
#   version = "<v>"            `nros version` must report `nros <v>`.
#   git = "<url>", rev = "<sha>"
#                              the CLI must be that commit: a store toolchain
#                              ~/.nros/toolchains/git-<sha>, or a checkout
#                              build whose checkout is at <sha>. Its SDK root
#                              (`nros locate nano-ros`) is that commit's tree.
#                              A checkout build must match its own sources
#                              (`nros source-stamp`), and the checkout must
#                              carry no edits to tracked files.
#   path = "<dir>"             the CLI must be <dir>'s own build.
#
# The last line names the toolchain the island builds with, e.g.
#   nros: OK (nano-ros git 7b81934ce678 ...)
set -u
cd "$(dirname "$0")/.." || exit 2
fail=0
FAIL() { echo "FAIL: $*"; fail=1; }
WARN() { echo "  WARNING: $*"; }

pin_file=nros-toolchain.toml
val() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p" "$pin_file" | head -1; }
[ -f "$pin_file" ] || { echo "FAIL: no $pin_file"; exit 1; }
pin_version="$(val version)" pin_git="$(val git)" pin_rev="$(val rev)" pin_path="$(val path)"

if ! cli="$(scripts/nros-cli.sh cli)"; then
    echo "nros: FAIL -- no CLI; see scripts/nros-cli.sh for how to install the pinned one"
    exit 1
fi
root="$(scripts/nros-cli.sh root)" || { echo "nros: FAIL -- $cli names no SDK root"; exit 1; }
ver_line="$("$cli" version 2>/dev/null | head -1)"
echo "nros CLI: $cli ($ver_line)"
echo "nros SDK root: $root"

if [ -n "$pin_version" ]; then
    want="nros $pin_version"
    [ "$ver_line" = "$want" ] || FAIL "$pin_file pins $pin_version, the CLI reports '$ver_line' -- install it: curl -fsSL https://raw.githubusercontent.com/NEWSLabNTU/nano-ros/main/scripts/install.sh | sh -s -- --version $pin_version"
    desc="nano-ros $pin_version"
elif [ -n "$pin_rev" ]; then
    head="$(git -C "$root" rev-parse HEAD 2>/dev/null || true)"
    if [ "$head" != "$pin_rev" ]; then
        FAIL "$pin_file pins ${pin_rev:0:12}, the CLI's tree $root is at ${head:-no git commit} -- build the pinned commit (scripts/nros-cli.sh) and set NROS_CLI"
    fi
    url="$(git -C "$root" remote get-url origin 2>/dev/null || true)"
    case "$url" in
        "${pin_git%.git}"|"${pin_git%.git}.git") ;;
        *) WARN "$root's origin is '${url:-none}', the pin names $pin_git (a fork carrying the same commit is fine)";;
    esac
    case "$cli" in
        */toolchains/git-"$pin_rev"/*) ;;  # a store toolchain: built and stamped by nros itself
        *)
            if out="$("$cli" source-stamp 2>&1)"; then :; else
                FAIL "$cli was built from other sources than $root holds -- rebuild it: (cd $root && scripts/bootstrap.sh --no-prompt)"
                sed 's/^/    /' <<<"$out" | head -6
            fi
            mod="$(git -C "$root" status --porcelain --untracked-files=no --ignore-submodules=all 2>/dev/null | awk '{print $2}')"
            [ -z "$mod" ] || FAIL "$root has edited tracked files, so it is not the pinned commit: $(echo $mod | cut -c1-160)"
            ;;
    esac
    desc="nano-ros git ${pin_rev:0:12} ($pin_git)"
elif [ -n "$pin_path" ]; then
    want="$(cd "$(dirname "$pin_file")" && cd "$pin_path" 2>/dev/null && pwd -P)"
    [ "$(cd "$root" && pwd -P)" = "$want" ] || FAIL "$pin_file pins the checkout ${want:-$pin_path}, the CLI's tree is $root"
    desc="nano-ros checkout $pin_path"
else
    FAIL "$pin_file names no version, git/rev or path"
fi

lr="$(env -u NROS_REPO_DIR -u nano_ros_ROOT "$cli" locate tool nros-launch-resolve 2>/dev/null || true)"
if [ -z "$lr" ] || [ ! -x "$lr" ]; then
    FAIL "the CLI finds no nros-launch-resolve -- rebuild the toolchain (scripts/bootstrap.sh builds both)"
fi

if [ "$fail" = 0 ]; then echo "nros: OK ($desc; CLI $cli)"
else echo "nros: FAIL -- the island builds with ${desc:-an unpinned CLI} only"; fi
[ "$fail" = 0 ]
