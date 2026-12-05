#!/usr/bin/env python3
"""Generate the island's trace-marker ids from the contract (phase7-W1).

The marker set is NOT typed by hand. It is read from the resolved SystemModel
(`just sync` writes build/nros/models/safety_island_bringup/system_model.yaml
from src/safety_island_bringup/launch/safety_island.contract.yaml), and one
marker is emitted per contract element that executes:

  node path        PATH_<node>_<path>_ENTRY / _EXIT     every `paths:` entry
  trigger input    TAKE_<node>_<endpoint>                every input that
                                                         triggers a path
  service client   CALL_<node>_<endpoint>                every `cli:` call site
  service server   SERVE_<node>_<endpoint>_ENTRY / _EXIT every `srv:` callback
  publisher        PUB_<node>_<endpoint>                 every contracted `pub:`
  lifecycle        <node>_INIT_DONE / _INIT_TIMEOUT      the handler's start-up
                                                         (LIFECYCLE below)
  supervision      SUPERVISOR_*                          the board's deadline
                                                         rung (SUPERVISION below)

Ids are assigned in that order, sorted by contract name inside each group,
starting at 1 (0 is never a marker). The lifecycle group is the one group
that is not read from the contract: rlm has no element for a node's start-up,
so its markers are listed here, and come last so that no contract id moves. A path's EXIT is always its ENTRY's id
plus one (the trace window's SPIN rule relies on it).

phase8-W17, the trace window (docs/tracing.md section 8). Each marker also
gets a RECORD POLICY, from the contract:

  every   a path that is not timer-triggered, a service call or callback, the
          take of a service request, and the take of a hazard-guarded input
          (a topic in some hazard's `monitors:`): its gaps are what the
          detector measures;
  change  every other take and every publish: recorded when the arg changes;
  spin    a timer-triggered path's ENTRY/EXIT: recorded when the ENTRY arg
          changes or on every Nth tick (N is CONFIG_ISLAND_TRACE_SPIN_KEEP).

and the header names the window's two markers: the TRIGGER is the ENTRY of
the detector path (the input-triggered path whose input is a hazard-guarded
input), the ARM is the take of that input. A contract change regenerates the table;
the header carries the model digest and the table digest, and the running
image writes both into the trace buffer, so a trace names the table it was
recorded against.

Usage (from the repository root; `just trace-gen` runs the first):
  gen_markers.py gen      write include/island_trace_markers.h + markers.json
  gen_markers.py check    exit 1 if either file differs from a fresh generation
  gen_markers.py sites    print the marker table with the source site of each
                          ISLAND_TRACE call (markdown), and exit 1 if a marker
                          has no call site
"""
import argparse
import hashlib
import json
import os
import subprocess
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MODEL = os.path.join(ROOT, "build/nros/models/safety_island_bringup/system_model.yaml")
BRINGUP = os.path.join(ROOT, "src/safety_island_bringup")


def nros_sdk_root():
    """The nano-ros SDK root of the island's nros CLI (scripts/nros-cli.sh:
    `nros locate nano-ros`); $NROS_SDK_ROOT when a recipe already resolved it.
    The island vendors no nano-ros tree."""
    root = os.environ.get("NROS_SDK_ROOT")
    if not root:
        r = subprocess.run([os.path.join(ROOT, "scripts/nros-cli.sh"), "root"],
                           capture_output=True, text=True)
        root = r.stdout.strip()
        if r.returncode != 0 or not root:
            sys.exit(f"{os.path.basename(sys.argv[0])}: no nano-ros SDK root: {r.stderr.strip()}")
    return root
HEADER = os.path.join(HERE, "include/island_trace_markers.h")
TABLE = os.path.join(HERE, "markers.json")
COMPONENT_DIRS = [
    "src/autoware_mrm_handler",
    "src/autoware_mrm_emergency_stop_operator",
    "src/autoware_mrm_comfortable_stop_operator",
    "src/zephyr_entry/src",
]
# Integer Kconfig values stated in these files are the knobs that size the
# image; the provenance record carries the value each one had in the BUILD
# (read from autoconf.h at compile time, not from these files).
KNOB_FILES = [
    "src/native_sim_entry/prj.conf",
    "src/native_sim_entry/prj-cyclonedds.conf",
    "src/zephyr_entry/prj.conf",
    "src/zephyr_entry/boards/mr_canhubk3_s32k344.conf",
]
# Since the nano-ros pin of phase10-B3 a nano-ros knob is not a Kconfig line
# but a knob table in the image's block (`[image.<id>.knobs.<table>]
# <name> = <value>`, RFC-0103 D2a), rendered into a Kconfig fragment at
# configure time. Its integer values are read here too, and named by the
# Kconfig symbol the pinned nano-ros registry maps them to. Every image block
# lives in the bringup since the nano-ros pin of 2026-11-10 (RFC-0121 D2;
# each entry package carried its own system.toml before).
KNOB_SYSTEMS = [
    "src/safety_island_bringup/system.toml",
]
KNOB_REGISTRY = "cmake/NanoRosKnobRegistry.cmake"  # in the nano-ros SDK root


# phase8-W27: mrm_handler's INIT -> RUN transition (docs/porting-notes.md 20).
# INIT_DONE's arg is the ms from construction to the tick that found every
# required input established (phase8-W28); INIT_TIMEOUT's is the bitmask of
# the inputs never heard in bits 0-3 (bit 0 availability, 1 operation mode
# state, 2 comfortable-stop status, 3 emergency-stop status) and of those
# heard but not yet established in bits 8-11, the same order.
# Exactly one of the two fires per boot, so the timeline can tell start-up
# from a fault.
LIFECYCLE = [
    ("/mrm_handler/init", "MRM_HANDLER_INIT_DONE", "lifecycle_done"),
    ("/mrm_handler/init", "MRM_HANDLER_INIT_TIMEOUT", "lifecycle_timeout"),
]

# phase11-S4/S7: the supervised deadline (CONFIG_ISLAND_SUPERVISOR,
# src/zephyr_entry/src/island_supervisor.c). Not contract elements either: the
# supervisor is the board's own rung below the executor. After LIFECYCLE, so
# no id above moves.
#   SUPERVISOR_DEADLINE    the reaction thread's verdict that a supervised
#                          route is past its due: arg route << 28 | due's
#                          uptime ms (low 28 bits); route 0 = the hpc_loss
#                          reaction (mrm_handler/call_mrm), 1 the
#                          executor's next supervised route, 2 the
#                          comfortable stop's standstill (phase11-S6), 3
#                          the emergency stop's (phase15-S2)
#   SUPERVISOR_SAFE_STATE  the fallback's start: the safe-state output
#                          driven; arg the cause, 1 a route deadline, 2 the
#                          SWT0 first timeout, 3 the executor's reaction hook
#   SUPERVISOR_INJECT      a commanded fault-tick overrun begins (the debug
#                          hook, mrm_handler_core.cpp): arg its ms,
#                          0xffffffff a stall that never ends; 0xfffffffd
#                          the comfortable stop made inert (phase11-S6:
#                          the operator answers but publishes no limit);
#                          phase15-S4 (CONFIG_ISLAND_DEBUG_FLOOR_INJECT,
#                          test image only): 0xfffffffc the emergency
#                          operate request dropped, 0xfffffffb the
#                          emergency operator's tick stalled (0xfffffff9:
#                          stalled after its handover; 0xfffffff8: stalled
#                          at once, whatever its state), 0xfffffffa the
#                          handler's speed held
#   SUPERVISOR_DIRECT      phase11-S6: the reaction thread's direct
#                          emergency publish: arg slot << 28 | seq (slot 0
#                          the handler's mrm_state + hazard, 1 the emergency
#                          operator's braking command)
#   SUPERVISOR_HANDOVER    phase11-S6: a slot's executor path publishes the
#                          emergency itself; arg the slot
#   SUPERVISOR_VEHICLE_FAULT phase15-S2: route 3 found the vehicle still
#                          moving under a braking command that ran a whole
#                          settle (a vehicle-side fault, latched); arg the
#                          last noted |v|, mm/s.
#   SUPERVISOR_RESUME      phase15-S6: the direct path resumed a slot whose
#                          executor path went silent after its handover;
#                          arg slot << 28 | how long it had been silent, ms
#   SUPERVISOR_FLOOR_WAIT  phase15-S6: route 3's due found the output
#                          latched but the island's braking command younger
#                          than the span: no verdict, re-armed; arg the new
#                          due's uptime ms (low 28 bits).
#   SUPERVISOR_RESPONSE    phase16: route 4's verdict, the floor's response
#                          check; arg verdict << 28 | the speed shed since
#                          its start, mm/s (verdict 0 met, 1 latched the
#                          direct path, 2 vehicle-side fault, 3 re-armed).
#                          Last, so no id above moves.
SUPERVISION = [
    ("/mrm_handler/call_mrm", "SUPERVISOR_DEADLINE", "supervisor_deadline"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_SAFE_STATE", "supervisor_safe_state"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_INJECT", "supervisor_inject"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_DIRECT", "supervisor_direct"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_HANDOVER", "supervisor_handover"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_VEHICLE_FAULT", "supervisor_vehicle_fault"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_RESUME", "supervisor_resume"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_FLOOR_WAIT", "supervisor_floor_wait"),
    ("/mrm_handler/call_mrm", "SUPERVISOR_RESPONSE", "supervisor_response"),
]

# phase9-W4: nano-ros's own trace markers, forwarded into the island's stream
# by the sink in include/island_trace.h. nano-ros numbers them in ITS block
# (callback_trace 16-20, the contract-violation markers 21-24, phase-474 I1),
# which overlaps the island's contract-generated ids 1..N. The island ids do
# not move (every recorded trace and every tool keyed on them stays valid);
# the forwarded ids are shifted into a reserved block instead:
#     island id = NROS_BASE + nano-ros id
# Only the violation markers (and, below, the takes of three inputs) are
# forwarded: the dispatch events 16-20 would
# cost a record per callback and the island already brackets the paths it
# measures. The four ids and the rule table are READ from the pinned
# nano-ros (monitor.rs), so a pin that moves them regenerates this table.
NROS_BASE = 256
NROS_MONITOR_RS = "packages/core/nros-node/src/executor/monitor.rs"  # in the nano-ros SDK root
NROS_VIOLATION_MARKERS = [
    # (monitor.rs constant, island marker name, what the arg carries)
    ("MARKER_VIOLATION", "NROS_VIOLATION", "seq << 8 | rule code (RULE_IDS index + 1)"),
    ("MARKER_VIOLATION_FQN", "NROS_VIOLATION_FQN", "FNV-1a 32 of the endpoint ref"),
    ("MARKER_VIOLATION_MEASURED", "NROS_VIOLATION_MEASURED", "measured"),
    ("MARKER_VIOLATION_DECLARED", "NROS_VIOLATION_DECLARED", "declared"),
]
# phase9-W4 rerun (nano-ros phase-474 I3, phase 9 W13's F4): the take events
# 25-27 (a sample taken, its source stamp sec, nsec), read from the pinned
# callback_trace.rs and forwarded at NROS_BASE + id (281-283) for the inputs
# below only. The sink replaces the slot handle in the take's arg with the
# input's index in this list (the island cannot name a C/C++ slot: nano-ros
# registers them as `sub#N`), drops the stamp's sec when it did not change
# since that input's last forwarded take, and forwards one take in `keep`.
# The stamp sits at byte 4 of each sample (a Header or a Time stamp first).
NROS_CALLBACK_TRACE_RS = "packages/core/nros-node/src/executor/callback_trace.rs"  # in the nano-ros SDK root
NROS_TAKE_MARKERS = [
    ("MARKER_TAKE", "NROS_TAKE", "input index << 24 | take seq (nano-ros: slot handle << 24 | seq)"),
    ("MARKER_TAKE_STAMP_SEC", "NROS_TAKE_STAMP_SEC", "source stamp sec (only when it changed for this input)"),
    ("MARKER_TAKE_STAMP_NSEC", "NROS_TAKE_STAMP_NSEC", "source stamp nanosec"),
]
# The dispatch events the sink reads: a timer's slot is learnt from the START
# that precedes its callback. They are forwarded for the ONE bound timer slot
# only (ISLAND_TRACE_TIMER_BIND, the emergency operator's 30 Hz timer), at
# NROS_BASE + id (274-275), so its tick-to-tick spacing is in the trace
# (phase9-W4 rerun, the 29773/30000 mHz readout). Every other slot's START/END
# is dropped: a record per callback would fill the buffer.
NROS_DISPATCH = [("MARKER_START", "START"), ("MARKER_END", "END")]
NROS_TIMER_MARKERS = {
    "START": ("NROS_TIMER_START", "timer slot (the bound timer only)"),
    "END": ("NROS_TIMER_END", "timer slot (the bound timer only)"),
}
# (subscriber endpoint ref, forward one take in N): the three inputs whose link
# hop F4 measures. velocity_status arrives at the bridge's rate (20-40 Hz,
# not downsampled by the gateway) and control_cmd at 30 Hz; both are thinned
# to about 2.5 Hz to fit the RAM trace window (phase9-C2: at 1 and
# 3 the takes were 40-46 % of the board trace's bytes; docs/tracing.md
# sections 8 and 9). operation_mode_state changes rarely and is kept whole.
NROS_TAKE_INPUTS = [
    ("/mrm_handler/velocity_status", 12),
    ("/mrm_handler/operation_mode_state", 1),
    ("/mrm_emergency_stop_operator/control_cmd", 12),
]
NROS_TAKE_STAMP_OFFSET = 4
# Stand-in endpoint refs the runtime uses for rules with no endpoint
# (monitor.rs: timer-overrun, deadline-miss -> "timer"; release-jitter -> "spin").
NROS_STAND_INS = ["timer", "spin"]


def fnv1a32(text):
    h = 0x811C9DC5
    for b in text.encode():
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def nros_violation_table(model):
    """The forwarded nano-ros markers, the rule table and the endpoint hashes,
    read from the pinned monitor.rs and the resolved model."""
    monitor_rs = os.path.join(nros_sdk_root(), NROS_MONITOR_RS)
    if not os.path.exists(monitor_rs):
        sys.exit(f"gen_markers: no {monitor_rs} in the nano-ros SDK root")
    src = open(monitor_rs).read()
    markers = []
    for const, name, arg in NROS_VIOLATION_MARKERS:
        m = re.search(rf"pub const {const}: u32 = (\d+);", src)
        if not m:
            sys.exit(f"gen_markers: {const} not found in the pinned monitor.rs (the pin predates phase-474 I1?)")
        nid = int(m.group(1))
        markers.append(dict(id=NROS_BASE + nid, nros_id=nid, name=name, kind="nros_violation", arg=arg))
    m = re.search(r"pub const RULE_IDS: \[&str; \d+\] = \[(.*?)\];", src, re.S)
    if not m:
        sys.exit("gen_markers: RULE_IDS not found in the pinned monitor.rs")
    rules = re.findall(r'"([a-z-]+)"', m.group(1))
    callback_trace_rs = os.path.join(nros_sdk_root(), NROS_CALLBACK_TRACE_RS)
    if not os.path.exists(callback_trace_rs):
        sys.exit(f"gen_markers: no {callback_trace_rs} in the nano-ros SDK root")
    cbt = open(callback_trace_rs).read()
    for const, name, arg in NROS_TAKE_MARKERS:
        m = re.search(rf"pub const {const}: u32 = (\d+);", cbt)
        if not m:
            sys.exit(f"gen_markers: {const} not found in the pinned callback_trace.rs (the pin predates phase-474 I3?)")
        nid = int(m.group(1))
        markers.append(dict(id=NROS_BASE + nid, nros_id=nid, name=name, kind="nros_take", arg=arg))
    dispatch = {}
    for const, name in NROS_DISPATCH:
        m = re.search(rf"pub const {const}: u32 = (\d+);", cbt)
        if not m:
            sys.exit(f"gen_markers: {const} not found in the pinned callback_trace.rs")
        dispatch[name] = int(m.group(1))
        tname, targ = NROS_TIMER_MARKERS[name]
        markers.append(dict(id=NROS_BASE + dispatch[name], nros_id=dispatch[name], name=tname,
                            kind="nros_timer", arg=targ))
    c = model["contracts"]
    subs = set(c.get("sub_endpoints", {}))
    for ref, _keep in NROS_TAKE_INPUTS:
        if ref not in subs:
            sys.exit(f"gen_markers: take input {ref} is not a subscriber endpoint of the contract")
    refs = sorted(set(c.get("pub_endpoints", {})) | set(c.get("sub_endpoints", {}))) + NROS_STAND_INS
    hashes = {f"{fnv1a32(r):08x}": r for r in refs}
    if len(hashes) != len(refs):
        sys.exit("gen_markers: two endpoint refs share an FNV-1a hash; the decoder could not tell them apart")
    takes = [dict(index=i, endpoint=ref, keep=keep, stamp_offset=NROS_TAKE_STAMP_OFFSET)
             for i, (ref, keep) in enumerate(NROS_TAKE_INPUTS)]
    return sorted(markers, key=lambda m: m["id"]), rules, hashes, dispatch, takes


def c_ident(s):
    return re.sub(r"[^A-Za-z0-9]", "_", s).strip("_").upper()


def split_endpoint(ep):
    # "/mrm_handler/operation_mode_availability" -> ("mrm_handler", "operation_mode_availability")
    parts = ep.strip("/").split("/", 1)
    return parts[0], parts[1]


def load_model(path):
    with open(path) as f:
        model = yaml.safe_load(f)
    stale = []
    for inp in model.get("meta", {}).get("inputs", []):
        p = os.path.join(BRINGUP, inp["path"])
        if not os.path.exists(p):
            continue
        with open(p, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != inp["sha256"]:
                stale.append(inp["path"])
    if stale:
        sys.exit(f"gen_markers: the model is STALE against {', '.join(stale)} -- run `just sync` first")
    return model


def build_table(model):
    c = model["contracts"]
    markers = []

    def add(name, kind, element, **extra):
        markers.append(dict(id=len(markers) + 1, name=name, kind=kind, element=element, **extra))

    paths = c.get("node_paths", {})
    for key in sorted(paths):
        p = paths[key]
        node, path = split_endpoint(key)
        trig = p.get("trigger", {})
        info = dict(node=node, trigger=trig.get("kind"))
        if "max_latency_ms" in p:
            info["max_latency_ms"] = p["max_latency_ms"]
        if trig.get("kind") == "timer":
            info["rate_hz"] = trig["value"]["rate_hz"]
        add(f"PATH_{c_ident(node)}_{c_ident(path)}_ENTRY", "path_entry", key, **info)
        add(f"PATH_{c_ident(node)}_{c_ident(path)}_EXIT", "path_exit", key, **info)
    takes = set()
    for key in sorted(paths):
        for ep in paths[key].get("input", []) or []:
            takes.add((ep, key))
    for ep, key in sorted(takes):
        node, name = split_endpoint(ep)
        add(f"TAKE_{c_ident(node)}_{c_ident(name)}", "take", ep, node=node, triggers=key)
    services = model["structure"].get("services", {})
    for srv in sorted(services):
        for ep in services[srv].get("client", []):
            node, name = split_endpoint(ep)
            add(f"CALL_{c_ident(node)}_{c_ident(name)}", "service_call", ep, node=node, service=srv)
    for srv in sorted(services):
        for ep in services[srv].get("server", []):
            node, name = split_endpoint(ep)
            add(f"SERVE_{c_ident(node)}_{c_ident(name)}_ENTRY", "service_serve_entry", ep, node=node, service=srv)
            add(f"SERVE_{c_ident(node)}_{c_ident(name)}_EXIT", "service_serve_exit", ep, node=node, service=srv)
    topics_by_pub = {}
    for topic, t in model["structure"].get("topics", {}).items():
        for ep in t.get("pub", []):
            topics_by_pub[ep] = topic
    for ep in sorted(c.get("pub_endpoints", {})):
        node, name = split_endpoint(ep)
        add(f"PUB_{c_ident(node)}_{c_ident(name)}", "publish", ep, node=node, topic=topics_by_pub.get(ep))
    for element, name, kind in LIFECYCLE + SUPERVISION:
        add(name, kind, element, node=split_endpoint(element)[0])
    return markers


REC_EVERY, REC_CHANGE, REC_SPIN_ENTRY, REC_SPIN_EXIT = 0, 1, 2, 3
REC_NAME = {REC_EVERY: "every", REC_CHANGE: "change", REC_SPIN_ENTRY: "spin", REC_SPIN_EXIT: "spin"}


def guarded_inputs(model):
    """Subscriber endpoints of the topics some hazard guards."""
    topics = model["structure"].get("topics", {})
    out = set()
    for hz in (model["contracts"].get("hazards") or {}).values():
        # The model's field is `guards` until model schema 4 renames it
        # `monitors` (nano-ros phase-534 W3); read both.
        for g in hz.get("monitors", hz.get("guards", [])) or []:
            for t in g.get("members", []) or []:
                out.update(topics.get(t, {}).get("sub", []))
    return out


def window_policy(model, markers):
    """(policy by id, trigger id, arm id) -- the trace window's inputs."""
    guarded = guarded_inputs(model)
    served = {ep for v in model["structure"].get("services", {}).values() for ep in v.get("server", [])}
    paths = model["contracts"].get("node_paths", {})
    policy = {}
    detectors = []
    for m in markers:
        k = m["kind"]
        if k in ("path_entry", "path_exit"):
            if m.get("trigger") == "timer":
                policy[m["id"]] = REC_SPIN_ENTRY if k == "path_entry" else REC_SPIN_EXIT
            else:
                policy[m["id"]] = REC_EVERY
            trig = paths.get(m["element"], {}).get("trigger", {})
            if k == "path_entry" and trig.get("kind") == "input" and \
                    set(trig.get("value") or []) & guarded:
                detectors.append(m)
        elif k == "take":
            # a hazard-guarded input, or a service request (event-driven): every one
            policy[m["id"]] = REC_EVERY if m["element"] in guarded or m["element"] in served else REC_CHANGE
        elif k == "publish":
            policy[m["id"]] = REC_CHANGE
        else:
            policy[m["id"]] = REC_EVERY
    for m in markers:
        if policy[m["id"]] == REC_SPIN_EXIT:
            prev = next(x for x in markers if x["id"] == m["id"] - 1)
            assert prev["kind"] == "path_entry" and prev["element"] == m["element"], m["name"]
    if len(detectors) != 1:
        sys.exit(f"gen_markers: the trace window needs exactly one detector path (an input-triggered path "
                 f"on a hazard-guarded input); the model has {[d['element'] for d in detectors]}")
    det = detectors[0]
    trig_inputs = set(paths[det["element"]]["trigger"]["value"]) & guarded
    arms = [m for m in markers if m["kind"] == "take" and m["element"] in trig_inputs]
    if len(arms) != 1:
        sys.exit(f"gen_markers: the trace window needs one take of the detector's guarded input, found "
                 f"{[a['name'] for a in arms]}")
    return policy, det["id"], arms[0]["id"]


def knob_registry():
    """(table, name) -> Kconfig symbol, from the pinned nano-ros registry."""
    p = os.path.join(nros_sdk_root(), KNOB_REGISTRY)
    if not os.path.exists(p):
        sys.exit(f"gen_markers: {p} is missing from the nano-ros SDK root")
    sets = dict(re.findall(r'^set\((NROS_KNOB_(?:KCONFIG_SYMBOL|IMAGE_TABLE|IMAGE_NAME)_[A-Z0-9_]+) (\S+)\)$',
                           open(p).read(), re.M))
    reg = {}
    for key, sym in sets.items():
        if key.startswith("NROS_KNOB_KCONFIG_SYMBOL_"):
            kid = key[len("NROS_KNOB_KCONFIG_SYMBOL_"):]
            table = sets.get("NROS_KNOB_IMAGE_TABLE_" + kid)
            name = sets.get("NROS_KNOB_IMAGE_NAME_" + kid)
            if table and name:
                reg[(table, name)] = "CONFIG_" + sym
    return reg


def system_knob_names():
    try:
        import tomllib
    except ModuleNotFoundError:  # python < 3.11
        import tomli as tomllib
    reg = None
    names = set()
    for rel in KNOB_SYSTEMS:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            # A moved file must not shrink the knob set without a word.
            sys.exit(f"gen_markers: {rel} is missing (KNOB_SYSTEMS)")
        with open(p, "rb") as f:
            doc = tomllib.load(f)
        for img_id, img in doc.get("image", {}).items():
            for table, rows in img.get("knobs", {}).items():
                for name, value in rows.items():
                    if isinstance(value, bool) or not isinstance(value, int):
                        continue  # integer knobs only, as KNOB_FILES' lines
                    reg = reg if reg is not None else knob_registry()
                    sym = reg.get((table, name))
                    if sym is None:
                        sys.exit(f"gen_markers: {rel}: [image.{img_id}.knobs.{table}] {name} "
                                 f"is not in {KNOB_REGISTRY}")
                    names.add(sym)
    return names


def knob_names():
    names = system_knob_names()
    for rel in KNOB_FILES:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        for line in open(p):
            m = re.match(r"\s*(CONFIG_[A-Z0-9_]+)=(-?\d+|0x[0-9a-fA-F]+)\s*(#.*)?$", line)
            if m:
                names.add(m.group(1))
    # The tracing knobs themselves are always part of the provenance.
    names |= {"CONFIG_RAM_TRACING_BUFFER_SIZE", "CONFIG_TRACING_PACKET_MAX_SIZE",
              "CONFIG_TRACING_BUFFER_SIZE", "CONFIG_SYS_CLOCK_HW_CYCLES_PER_SEC"}
    return sorted(names)


def entity_counts(model):
    c = model["contracts"]
    s = model["structure"]["services"]
    timers = sum(1 for p in c.get("node_paths", {}).values() if p.get("trigger", {}).get("kind") == "timer")
    return dict(
        pub=len(c.get("pub_endpoints", {})),
        sub=len(c.get("sub_endpoints", {})),
        srv=sum(len(v.get("server", [])) for v in s.values()),
        cli=sum(len(v.get("client", [])) for v in s.values()),
        timer=timers,
    )


def render(model, markers):
    if len(markers) >= NROS_BASE:
        sys.exit(f"gen_markers: {len(markers)} island markers reach the nano-ros block at {NROS_BASE}")
    nros_markers, rules, hashes, dispatch, takes = nros_violation_table(model)
    viol = [m for m in nros_markers if m["kind"] == "nros_violation"]
    take_mk = {m["name"]: m for m in nros_markers if m["kind"] == "nros_take"}
    policy, trigger_id, arm_id = window_policy(model, markers)
    for m in markers:
        m["record"] = REC_NAME[policy[m["id"]]]
    inputs = {i["path"]: i["sha256"] for i in model["meta"]["inputs"]}
    contract_sha = inputs.get("launch/safety_island.contract.yaml", "unknown")
    # the forwarded nano-ros ids are part of what the image emits, so of the digest
    table_sha = hashlib.sha256(
        json.dumps([[m["id"], m["name"], m["element"]] for m in markers] +
                   [[m["id"], m["name"], "nano-ros"] for m in nros_markers] + [rules]).encode()).hexdigest()
    counts = entity_counts(model)
    knobs = knob_names()
    out = []
    w = out.append
    w("/* GENERATED by src/safety_island_tracing/gen_markers.py -- DO NOT EDIT.")
    w(" *")
    w(" * Trace-marker ids for the safety island, one per executing contract element")
    w(" * of src/safety_island_bringup/launch/safety_island.contract.yaml, read from")
    w(" * the resolved model (`just sync`). Regenerate with `just trace-gen`; the")
    w(" * meaning of every id is in markers.json beside this file and in")
    w(" * docs/tracing.md. */")
    w("#ifndef ISLAND_TRACE_MARKERS_H")
    w("#define ISLAND_TRACE_MARKERS_H")
    w("")
    w(f'#define ISLAND_TRACE_CONTRACT_SHA256 "{contract_sha}"')
    w(f'#define ISLAND_TRACE_TABLE_SHA256 "{table_sha}"')
    w(f"#define ISLAND_TRACE_MARKER_COUNT {len(markers)}")
    w('#define ISLAND_TRACE_ENTITIES "pub={pub},sub={sub},srv={srv},cli={cli},timer={timer}"'.format(**counts))
    w("")
    width = max(len(m["name"]) for m in markers) + len("ISLAND_MK_")
    for m in markers:
        w(f"#define {('ISLAND_MK_' + m['name']).ljust(width)} {m['id']:3d} /* {m['kind']:<20} {m['element']} */")
    w("")
    w("/* The trace window (phase8-W17, include/island_trace.h, docs/tracing.md")
    w(" * section 8): the record policy of every id (index 0 unused), the trigger")
    w(" * (the detector path's ENTRY) and the arm (the take of its guarded input). */")
    w("#define ISLAND_TRACE_REC_EVERY 0")
    w("#define ISLAND_TRACE_REC_CHANGE 1")
    w("#define ISLAND_TRACE_REC_SPIN_ENTRY 2")
    w("#define ISLAND_TRACE_REC_SPIN_EXIT 3")
    w("#define ISLAND_TRACE_POLICY_TABLE { 0, " + ", ".join(str(policy[m["id"]]) for m in markers) + " }")
    w(f"#define ISLAND_TRACE_TRIGGER_MARKER {trigger_id} /* {markers[trigger_id - 1]['name']} */")
    w(f"#define ISLAND_TRACE_ARM_MARKER {arm_id} /* {markers[arm_id - 1]['name']} */")
    w("")
    w("/* phase9-W4: nano-ros's contract-violation markers, forwarded by the sink in")
    w(" * include/island_trace.h at island id = ISLAND_TRACE_NROS_BASE + nano-ros id")
    w(" * (nano-ros numbers them in a block that overlaps the ids above). A stored")
    w(" * violation is four records in a row; the first one also opens the trace")
    w(" * window. Ids read from the pinned monitor.rs. */")
    w(f"#define ISLAND_TRACE_NROS_BASE {NROS_BASE}")
    w(f"#define ISLAND_TRACE_NROS_FIRST {viol[0]['nros_id']}")
    w(f"#define ISLAND_TRACE_NROS_LAST {viol[-1]['nros_id']}")
    nw = max(len(m["name"]) for m in nros_markers) + len("ISLAND_MK_")
    for m in nros_markers:
        w(f"#define {('ISLAND_MK_' + m['name']).ljust(nw)} {m['id']:3d} /* nano-ros {m['nros_id']}: {m['arg']} */")
    w("")
    w("/* phase9-W4 rerun (phase-474 I3, F4): the nano-ros ids the sink reads, and")
    w(" * the inputs whose takes it forwards (index, one in KEEP, stamp offset). */")
    w(f"#define ISLAND_TRACE_NROS_START {dispatch['START']}")
    w(f"#define ISLAND_TRACE_NROS_END {dispatch['END']}")
    w(f"#define ISLAND_TRACE_NROS_TAKE {take_mk['NROS_TAKE']['nros_id']}")
    w(f"#define ISLAND_TRACE_NROS_TAKE_STAMP_SEC {take_mk['NROS_TAKE_STAMP_SEC']['nros_id']}")
    w(f"#define ISLAND_TRACE_NROS_TAKE_STAMP_NSEC {take_mk['NROS_TAKE_STAMP_NSEC']['nros_id']}")
    w(f"#define ISLAND_TRACE_TAKE_INPUTS {len(takes)}")
    w(f"#define ISLAND_TRACE_TAKE_STAMP_OFFSET {NROS_TAKE_STAMP_OFFSET}")
    tw = max(len(c_ident(t["endpoint"])) for t in takes) + len("ISLAND_TRACE_TAKE_KEEP_")
    for t in takes:
        w(f"#define {('ISLAND_TRACE_TAKE_' + c_ident(t['endpoint'])).ljust(tw)} {t['index']} /* {t['endpoint']} */")
        w(f"#define {('ISLAND_TRACE_TAKE_KEEP_' + c_ident(t['endpoint'])).ljust(tw)} {t['keep']}")
    # phase9-C2: the keeps in index order, for the provenance (a trace says how
    # its takes were thinned; the table digest does not cover the keeps)
    w(f'#define ISLAND_TRACE_TAKE_KEEPS "{",".join(str(t["keep"]) for t in takes)}"')
    w("")
    w("/* Knobs that size the image, as the build delivered them (autoconf.h). */")
    for k in knobs:
        short = k[len("CONFIG_"):]
        w(f"#ifdef {k}")
        w(f'#define ISLAND_TRACE_KNOB_{short} ";{short}=" ISLAND_TRACE_STR({k})')
        w("#else")
        w(f'#define ISLAND_TRACE_KNOB_{short} ""')
        w("#endif")
    w("#define ISLAND_TRACE_KNOBS \\")
    for k in knobs:
        w(f"  ISLAND_TRACE_KNOB_{k[len('CONFIG_'):]} \\")
    w("  \"\"")
    w("")
    w("#endif /* ISLAND_TRACE_MARKERS_H */")
    header = "\n".join(out) + "\n"
    table = json.dumps(dict(
        generator="src/safety_island_tracing/gen_markers.py",
        contract_sha256=contract_sha,
        table_sha256=table_sha,
        entities=counts,
        knobs=knobs,
        window=dict(trigger=trigger_id, arm=arm_id),
        markers=markers,
        nros=dict(base=NROS_BASE, markers=nros_markers, rule_ids=rules, endpoint_hashes=hashes,
                  take_inputs=takes),
    ), indent=1) + "\n"
    return header, table


def find_sites(markers):
    sites = {m["name"]: [] for m in markers}
    pat = re.compile(r"ISLAND_TRACE\(\s*ISLAND_MK_([A-Z0-9_]+)")
    func = re.compile(r"^[A-Za-z][\w:<>,\s\*&]*?\b([A-Za-z_][\w]*::[A-Za-z_]\w*)\s*\(")
    for d in COMPONENT_DIRS:
        for dirpath, _, files in os.walk(os.path.join(ROOT, d)):
            for fn in sorted(files):
                if not fn.endswith((".cpp", ".hpp", ".c", ".h")):
                    continue
                p = os.path.join(dirpath, fn)
                cur = "?"
                for n, line in enumerate(open(p, encoding="utf-8"), 1):
                    fm = func.match(line)
                    if fm:
                        cur = fm.group(1).split("::")[-1]
                    for mm in pat.finditer(line):
                        sites.setdefault(mm.group(1), []).append(
                            f"{os.path.relpath(p, ROOT)}:{n} ({cur})")
    return sites


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["gen", "check", "sites"])
    ap.add_argument("--model", default=MODEL)
    a = ap.parse_args()
    if not os.path.exists(a.model):
        sys.exit(f"gen_markers: no resolved model at {a.model} -- run `just sync` first")
    model = load_model(a.model)
    markers = build_table(model)
    header, table = render(model, markers)
    if a.cmd == "gen":
        os.makedirs(os.path.dirname(HEADER), exist_ok=True)
        open(HEADER, "w").write(header)
        open(TABLE, "w").write(table)
        print(f"gen_markers: {len(markers)} markers -> {os.path.relpath(HEADER, ROOT)}, {os.path.relpath(TABLE, ROOT)}")
        return 0
    if a.cmd == "check":
        bad = [p for p, want in ((HEADER, header), (TABLE, table))
               if not os.path.exists(p) or open(p).read() != want]
        for p in bad:
            print(f"gen_markers: {os.path.relpath(p, ROOT)} is stale against the model -- run `just trace-gen`")
        if not bad:
            print(f"gen_markers: header and table current ({len(markers)} markers)")
        return 1 if bad else 0
    sites = find_sites(markers)
    known = {m["name"] for m in markers}
    missing = 0
    print("| id | marker | contract element | source site |")
    print("| ---: | --- | --- | --- |")
    for m in markers:
        s = sites.get(m["name"]) or []
        if not s:
            missing += 1
        print(f"| {m['id']} | `{m['name']}` | `{m['element']}` ({m['kind']}) | "
              f"{'<br>'.join(s) if s else '**NO CALL SITE**'} |")
    unknown = sorted(set(sites) - known)
    for u in unknown:
        print(f"gen_markers: call site names an unknown marker ISLAND_MK_{u}", file=sys.stderr)
    if missing:
        print(f"gen_markers: {missing} marker(s) have no call site", file=sys.stderr)
    return 1 if (missing or unknown) else 0


if __name__ == "__main__":
    sys.exit(main())
