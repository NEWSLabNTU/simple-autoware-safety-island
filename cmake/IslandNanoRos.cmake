# find_package(nano_ros) for the island's Zephyr entries, from ONE tree: the
# SDK root of the island's nros CLI (scripts/nros-cli.sh, `nros locate
# nano-ros`). The island vendors no nano-ros.
#
# Unpinned, find_package() is free to resolve nano_ros from anywhere on
# CMAKE_PREFIX_PATH -- on a machine that also has a nano-ros checkout it
# silently picks that one up, and the build then uses ANOTHER tree's cmake
# verbs and codegen against THIS tree's sources. It fails far away from the
# cause: caps in nros-codegen.toml stop being applied, every type reads as
# unbounded, and the static_asserts fire on messages nobody touched. The tell
# is `nano_ros_DIR` in CMakeCache.txt naming a tree the CLI does not.
#
# The just recipes pass -Dnano_ros_ROOT=<sdk root>; a bare `west build` asks
# the CLI the same question here. An explicit -Dnano_ros_DIR= still wins.
if(NOT DEFINED nano_ros_DIR)
    if(DEFINED nano_ros_ROOT AND NOT nano_ros_ROOT STREQUAL "")
        set(_island_nros_sdk "${nano_ros_ROOT}")
    else()
        execute_process(
            COMMAND "${CMAKE_CURRENT_LIST_DIR}/../scripts/nros-cli.sh" root
            OUTPUT_VARIABLE _island_nros_sdk
            ERROR_VARIABLE _island_nros_err
            RESULT_VARIABLE _island_nros_rc
            OUTPUT_STRIP_TRAILING_WHITESPACE)
        if(NOT _island_nros_rc EQUAL 0 OR _island_nros_sdk STREQUAL "")
            message(FATAL_ERROR
                "no nano-ros SDK root: ${_island_nros_err}"
                "Install the toolchain nros-toolchain.toml pins and put its nros "
                "on PATH or in NROS_CLI (scripts/nros-cli.sh), or pass "
                "-Dnano_ros_ROOT=<sdk root>.")
        endif()
    endif()
    set(nano_ros_DIR "${_island_nros_sdk}"
        CACHE PATH "nano-ros SDK root backing this island (the nros CLI's `nros locate nano-ros`)")
endif()
find_package(nano_ros REQUIRED)
if(DEFINED nano_ros_ROOT AND NOT nano_ros_ROOT STREQUAL "")
    get_filename_component(_island_nros_resolved "${nano_ros_DIR}" REALPATH)
    get_filename_component(_island_nros_expected "${nano_ros_ROOT}" REALPATH)
    if(NOT _island_nros_resolved STREQUAL _island_nros_expected)
        message(WARNING
            "nano_ros resolved to ${_island_nros_resolved}, NOT the SDK root "
            "${_island_nros_expected} this build names. That is supported, but "
            "say so deliberately -- an ACCIDENTAL one produces unbounded-type "
            "errors in untouched messages.")
    endif()
endif()
