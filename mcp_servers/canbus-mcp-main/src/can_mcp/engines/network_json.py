"""Stage 7: build Vector-compatible DBC databases from a neutral JSON bundle.

Many CAN databases live in proprietary or in-house tooling (vendor ECU
configuration databases, spreadsheets, internal schema stores). Those formats
cannot be supported here: they are closed, site-specific, and often cover far
more than CAN.

This module defines the opposite half of that problem — a small, open,
vendor-neutral interchange document, the **CAN network bundle** — and turns it
into a standards-compliant `.dbc`. A site exports its proprietary database to a
bundle with its own local tooling, and everything downstream (DBC generation,
validation, CANalyzer/CANoe ingestion) is handled here with no proprietary
knowledge involved.

The bundle carries the network-level metadata that `.dbc` can hold but most
ad-hoc exporters drop: network name, bit rate, bus type, per-message cycle time
and send type, and node topology.

See `docs/can-network-bundle.md` for the full schema.
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from pathlib import Path

import cantools
import cantools.database.can as can
from cantools.database.can.formats.dbc import DbcSpecifics
from cantools.database.can.formats.dbc.dbc_attribute import DbcAttribute
from cantools.database.can.formats.dbc.dbc_attribute_definition import DbcAttributeDefinition
from cantools.database.can.formats.dbc.dbc_writer import (
    ATTRIBUTE_DEFINITION_GENMSGCYCLETIME,
    ATTRIBUTE_DEFINITION_GENSIGSTARTVALUE,
)
from cantools.database.conversion import BaseConversion

from can_mcp.config import resolve_workspace_path
from can_mcp.models.errors import CanMcpError
from can_mcp.utils import bitmath, transactions

BUNDLE_FORMAT = "can-network-bundle"
SUPPORTED_BUNDLE_VERSIONS = {"1.0"}

# DBC identifiers are C identifiers. Vector tools reject anything else.
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_LITTLE = {"little_endian", "little", "intel", "1", "@1"}
_BIG = {"big_endian", "big", "motorola", "0", "@0"}

# Send types as CANdb++ defines them for the GenMsgSendType enum.
_SEND_TYPES = ["Cyclic", "Event", "CyclicAndEvent", "NotUsed", "OnChange", "OnRequest", "IfActive"]


# ---------------------------------------------------------------------------
# bundle loading & validation
# ---------------------------------------------------------------------------

def _load_bundle(bundle_path: str) -> tuple[dict, Path]:
    path = resolve_workspace_path(bundle_path)
    if not path.exists():
        raise CanMcpError(
            "FILE_NOT_FOUND", f"Bundle not found at '{bundle_path}'.",
            "Check the path is correct and relative to the workspace root.",
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CanMcpError(
            "BUNDLE_PARSE_ERROR", f"'{bundle_path}' is not valid JSON: {exc}",
            "Check the exporter wrote complete, UTF-8 encoded JSON.",
        ) from exc

    if not isinstance(data, dict):
        raise CanMcpError(
            "BUNDLE_INVALID", "The bundle root must be a JSON object.",
            "See docs/can-network-bundle.md for the expected shape.",
        )

    fmt = data.get("format")
    if fmt != BUNDLE_FORMAT:
        raise CanMcpError(
            "BUNDLE_INVALID",
            f"Expected \"format\": \"{BUNDLE_FORMAT}\", found {fmt!r}.",
            "This tool only reads CAN network bundles. See docs/can-network-bundle.md.",
        )

    version = str(data.get("version", ""))
    if version not in SUPPORTED_BUNDLE_VERSIONS:
        raise CanMcpError(
            "BUNDLE_VERSION_UNSUPPORTED",
            f"Bundle version {version!r} is not supported (this build reads "
            f"{sorted(SUPPORTED_BUNDLE_VERSIONS)}).",
            "Upgrade can-engineering-mcp, or export an older bundle version.",
        )

    networks = data.get("networks")
    if not isinstance(networks, list) or not networks:
        raise CanMcpError(
            "BUNDLE_INVALID", "The bundle contains no networks.",
            "\"networks\" must be a non-empty array.",
        )
    return data, path


def _sanitize_identifier(raw: str, fallback: str, renames: list[dict]) -> str:
    """Return a DBC-legal identifier, recording any change that was needed.

    Vector tools reject names that are not C identifiers, so 'MCAN1 (MUX5-B)'
    has to become 'MCAN1_MUX5_B_'. Every substitution is reported rather than
    being applied silently, because the name is what the user will search for
    in CANalyzer.
    """
    name = (raw or "").strip()
    if not name:
        name = fallback
    if _IDENTIFIER_RE.match(name):
        return name

    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name)
    cleaned = re.sub(r"_{2,}", "_", cleaned)
    if not cleaned or not re.match(r"^[A-Za-z_]", cleaned):
        cleaned = f"_{cleaned}" if cleaned else fallback
    renames.append({"from": raw, "to": cleaned})
    return cleaned


def _unique(name: str, taken: set[str], renames: list[dict], kind: str) -> str:
    if name not in taken:
        taken.add(name)
        return name
    for suffix in range(2, 1000):
        candidate = f"{name}_{suffix}"
        if candidate not in taken:
            taken.add(candidate)
            renames.append({"from": name, "to": candidate, "reason": f"duplicate {kind} name"})
            return candidate
    raise CanMcpError(
        "NAME_COLLISION", f"Could not make {kind} name '{name}' unique.",
        "Rename the offending entries in the bundle.",
    )


def _byte_order(raw, where: str) -> str:
    text = str(raw if raw is not None else "little_endian").strip().lower()
    if text in _LITTLE:
        return "little_endian"
    if text in _BIG:
        return "big_endian"
    raise CanMcpError(
        "BUNDLE_INVALID", f"Unknown byte_order {raw!r} on {where}.",
        "Use 'little_endian' (Intel) or 'big_endian' (Motorola).",
    )


# ---------------------------------------------------------------------------
# network -> cantools database
# ---------------------------------------------------------------------------

def _set_global_int_attribute(db: can.Database, name: str, value: int, maximum: int, default: int) -> None:
    if db.dbc is None:
        db.dbc = DbcSpecifics()
    definition = DbcAttributeDefinition(
        name=name, default_value=default, kind=None, type_name="INT", minimum=0, maximum=maximum)
    db.dbc.attribute_definitions[name] = definition
    db.dbc.attributes[name] = DbcAttribute(value=value, definition=definition)


def _set_global_string_attribute(db: can.Database, name: str, value: str, default: str) -> None:
    if db.dbc is None:
        db.dbc = DbcSpecifics()
    definition = DbcAttributeDefinition(
        name=name, default_value=default, kind=None, type_name="STRING")
    db.dbc.attribute_definitions[name] = definition
    db.dbc.attributes[name] = DbcAttribute(value=value, definition=definition)


def _send_type_definition() -> DbcAttributeDefinition:
    """BA_DEF_ BO_ "GenMsgSendType" ENUM "Cyclic","Event",... as CANdb++ writes it.

    A DBC ENUM attribute value is stored as the *index* into the choice list,
    not as the label, so the per-message BA_ carries an integer.
    """
    definition = DbcAttributeDefinition(
        name="GenMsgSendType", default_value="Cyclic", kind="BO_", type_name="ENUM")
    definition.choices = list(_SEND_TYPES)
    return definition


def _build_signal(raw: dict, message_name: str, taken: set[str], renames: list[dict]) -> can.Signal:
    if not isinstance(raw, dict):
        raise CanMcpError("BUNDLE_INVALID", f"A signal in '{message_name}' is not an object.",
                          "Each entry of \"signals\" must be a JSON object.")

    name = _unique(
        _sanitize_identifier(raw.get("name", ""), "Signal", renames), taken, renames, "signal")

    try:
        start = int(raw["start_bit"])
        length = int(raw["length"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CanMcpError(
            "BUNDLE_INVALID", f"Signal '{name}' in '{message_name}' needs integer "
            f"start_bit and length.",
            "Both fields are required on every signal.") from exc

    if length < 1:
        raise CanMcpError("BUNDLE_INVALID", f"Signal '{name}' has length {length}.",
                          "Signal length must be at least 1 bit.")

    choices = None
    table = raw.get("value_table")
    if isinstance(table, dict) and table:
        try:
            choices = OrderedDict(sorted((int(k), str(v)) for k, v in table.items()))
        except (TypeError, ValueError) as exc:
            raise CanMcpError(
                "BUNDLE_INVALID", f"value_table keys on '{name}' must be integers.",
                "Use raw signal values as the keys, e.g. {\"0\": \"Off\", \"1\": \"On\"}.") from exc

    return can.Signal(
        name=name,
        start=start,
        length=length,
        byte_order=_byte_order(raw.get("byte_order"), f"signal '{name}'"),
        is_signed=bool(raw.get("is_signed", False)),
        conversion=BaseConversion.factory(
            scale=float(raw.get("factor", 1.0)),
            offset=float(raw.get("offset", 0.0)),
            choices=choices,
            is_float=bool(raw.get("is_float", False)),
        ),
        minimum=raw.get("minimum"),
        maximum=raw.get("maximum"),
        unit=(raw.get("unit") or None),
        comment=(raw.get("comment") or None),
        receivers=[_sanitize_identifier(r, "Node", renames) for r in raw.get("receivers", []) or []],
    )


def _build_network(network: dict, allow_duplicate_ids: bool) -> tuple[can.Database, dict]:
    renames: list[dict] = []
    warnings: list[str] = []
    send_type_def = _send_type_definition()

    net_name = _sanitize_identifier(network.get("name", ""), "Network", renames)
    messages_raw = network.get("messages") or []
    if not isinstance(messages_raw, list):
        raise CanMcpError("BUNDLE_INVALID", f"\"messages\" on network '{net_name}' must be an array.",
                          "See docs/can-network-bundle.md.")

    node_names: list[str] = []
    seen_nodes: set[str] = set()

    def add_node(raw_name: str) -> str:
        clean = _sanitize_identifier(raw_name, "Node", renames)
        if clean not in seen_nodes:
            seen_nodes.add(clean)
            node_names.append(clean)
        return clean

    for node in network.get("nodes") or []:
        add_node(node.get("name", "") if isinstance(node, dict) else str(node))

    taken_messages: set[str] = set()
    by_frame_id: dict[tuple[int, bool], list[str]] = {}
    messages: list[can.Message] = []

    for raw in messages_raw:
        if not isinstance(raw, dict):
            raise CanMcpError("BUNDLE_INVALID", f"A message on '{net_name}' is not an object.",
                              "Each entry of \"messages\" must be a JSON object.")

        name = _unique(
            _sanitize_identifier(raw.get("name", ""), "Message", renames),
            taken_messages, renames, "message")

        try:
            frame_id = int(raw["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CanMcpError("BUNDLE_INVALID", f"Message '{name}' needs an integer \"id\".",
                              "Give the raw arbitration ID as an integer.") from exc

        is_extended = bool(raw.get("is_extended", frame_id > 0x7FF))
        limit = 0x1FFFFFFF if is_extended else 0x7FF
        if not 0 <= frame_id <= limit:
            raise CanMcpError(
                "BUNDLE_INVALID",
                f"Message '{name}' has id 0x{frame_id:X}, outside the "
                f"{'29' if is_extended else '11'}-bit range.",
                "Fix the identifier, or set \"is_extended\": true.")

        by_frame_id.setdefault((frame_id, is_extended), []).append(name)

        dlc = int(raw.get("dlc", 8))
        if not 0 <= dlc <= 64:
            raise CanMcpError("BUNDLE_INVALID", f"Message '{name}' has dlc {dlc}.",
                              "DLC must be 0-8 for Classical CAN, up to 64 for CAN FD.")

        senders = [add_node(s) for s in raw.get("senders", []) or []]

        taken_signals: set[str] = set()
        signals = [_build_signal(s, name, taken_signals, renames) for s in raw.get("signals", []) or []]
        for signal in signals:
            for receiver in signal.receivers:
                add_node(receiver)

        cycle_time = raw.get("cycle_time_ms")
        message = can.Message(
            frame_id=frame_id,
            name=name,
            length=dlc,
            signals=signals,
            senders=senders,
            comment=(raw.get("comment") or None),
            cycle_time=int(cycle_time) if cycle_time not in (None, "") else None,
            is_extended_frame=is_extended,
            is_fd=bool(raw.get("is_fd", False)),
            strict=False,
        )

        overlaps = bitmath.find_bit_overlaps(message)
        if overlaps:
            detail = ", ".join(f"{o.signal_a}<->{o.signal_b}" for o in overlaps)
            raise CanMcpError(
                "SIGNAL_BIT_OVERLAP",
                f"Message '{name}' on '{net_name}' has overlapping signals: {detail}.",
                "Fix the layout in the source database and re-export the bundle.",
                extra={"conflict_layout": bitmath.render_ascii_grid(message)},
            )
        overflow = bitmath.signals_exceeding_dlc(message)
        if overflow:
            raise CanMcpError(
                "SIGNAL_EXCEEDS_DLC",
                f"Signal(s) {overflow} exceed the {dlc * 8}-bit frame of '{name}' on '{net_name}'.",
                "Increase the DLC or shrink the signal in the source database.",
                extra={"conflict_layout": bitmath.render_ascii_grid(message)},
            )

        send_type = raw.get("send_type")
        if send_type:
            canonical = next((s for s in _SEND_TYPES if s.lower() == str(send_type).lower()), None)
            if canonical is None:
                warnings.append(
                    f"Message '{name}': send_type '{send_type}' is not a CANdb++ "
                    f"GenMsgSendType value and was not written.")
            else:
                if message.dbc is None:
                    message.dbc = DbcSpecifics()
                message.dbc.attributes["GenMsgSendType"] = DbcAttribute(
                    value=_SEND_TYPES.index(canonical), definition=send_type_def)

        messages.append(message)

    duplicates = {
        f"0x{fid:X}{'x' if ext else ''}": names
        for (fid, ext), names in by_frame_id.items() if len(names) > 1
    }
    if duplicates and not allow_duplicate_ids:
        raise CanMcpError(
            "DUPLICATE_FRAME_ID",
            f"Network '{net_name}' sends more than one message on the same arbitration "
            f"ID: {duplicates}. CANalyzer will only decode the first.",
            "Give each message a unique ID, or pass allow_duplicate_ids=true to emit "
            "the file anyway.",
            extra={"duplicates": duplicates},
        )
    if duplicates:
        warnings.append(f"Emitted with duplicate arbitration IDs: {duplicates}")

    if not node_names:
        node_names = ["Vector__XXX"]
        warnings.append("No nodes were declared; a placeholder node was written.")

    # The bit rate has to travel on a Bus object, not as a hand-set attribute:
    # cantools deletes any "Baudrate" attribute on dump and re-derives it from
    # database.buses[0].baudrate. Going through the Bus is also what makes the
    # value land where CANdb++ and CANalyzer look for it.
    baudrate = network.get("baudrate")
    is_fd = any(m.is_fd for m in messages)
    bus = can.Bus(
        name=net_name,
        comment=(network.get("comment") or None),
        baudrate=int(baudrate) if baudrate else None,
        fd_baudrate=int(network["fd_baudrate"]) if network.get("fd_baudrate") else None,
    )

    db = can.Database(
        messages=messages,
        nodes=[can.Node(name=n, comment=None) for n in node_names],
        buses=[bus],
        strict=False,
    )
    if db.dbc is None:
        db.dbc = DbcSpecifics()

    if baudrate:
        # cantools raises if a bus declares a baudrate with no definition for
        # the attribute it writes it into.
        db.dbc.attribute_definitions["Baudrate"] = DbcAttributeDefinition(
            name="Baudrate", default_value=500_000, kind=None, type_name="INT",
            minimum=0, maximum=10_000_000)
        # BusSpeed is the name this server's own templates use; keep both so a
        # generated database and a converted one look the same to a reader.
        _set_global_int_attribute(db, "BusSpeed", int(baudrate), maximum=10_000_000, default=500_000)

    bus_type = network.get("bus_type") or ("CAN FD" if is_fd else "CAN")
    _set_global_string_attribute(db, "BusType", str(bus_type), default="CAN")
    if network.get("comment"):
        _set_global_string_attribute(db, "NetworkComment", str(network["comment"]), default="")

    db.dbc.attribute_definitions.setdefault("GenMsgCycleTime", ATTRIBUTE_DEFINITION_GENMSGCYCLETIME)
    db.dbc.attribute_definitions.setdefault("GenSigStartValue", ATTRIBUTE_DEFINITION_GENSIGSTARTVALUE)
    db.dbc.attribute_definitions.setdefault("GenMsgSendType", send_type_def)
    # VFrameFormat makes the standard/extended distinction explicit for tools
    # that read it rather than inferring from the ID bit.
    db.dbc.attribute_definitions.setdefault(
        "VFrameFormat",
        DbcAttributeDefinition(name="VFrameFormat", default_value=0, kind="BO_",
                               type_name="INT", minimum=0, maximum=15))

    report = {
        "network": net_name,
        "baudrate": int(baudrate) if baudrate else None,
        "bus_type": str(bus_type),
        "message_count": len(messages),
        "signal_count": sum(len(m.signals) for m in messages),
        "node_count": len(node_names),
        "nodes": node_names,
        "renamed": renames,
        "warnings": warnings,
    }
    return db, report


def _verify_round_trip(text: str, expected_messages: int, expected_signals: int) -> list[str]:
    """Read our own output back and confirm nothing was lost on the way out."""
    problems: list[str] = []
    try:
        reloaded = cantools.database.load_string(text, database_format="dbc", strict=False)
    except Exception as exc:  # noqa: BLE001 - any parse failure is a hard problem
        return [f"The generated DBC could not be parsed back: {exc}"]

    if len(reloaded.messages) != expected_messages:
        problems.append(
            f"Message count changed on round trip: wrote {expected_messages}, read back "
            f"{len(reloaded.messages)}.")
    actual_signals = sum(len(m.signals) for m in reloaded.messages)
    if actual_signals != expected_signals:
        problems.append(
            f"Signal count changed on round trip: wrote {expected_signals}, read back "
            f"{actual_signals}.")
    return problems


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------

def inspect_network_bundle(bundle_path: str) -> dict:
    """Summarize a CAN network bundle without writing anything."""
    data, path = _load_bundle(bundle_path)

    networks = []
    for network in data["networks"]:
        messages = network.get("messages") or []
        signal_total = sum(len(m.get("signals") or []) for m in messages if isinstance(m, dict))
        cycles = sorted({
            m.get("cycle_time_ms") for m in messages
            if isinstance(m, dict) and m.get("cycle_time_ms")
        })
        networks.append({
            "name": network.get("name"),
            "baudrate": network.get("baudrate"),
            "bus_type": network.get("bus_type"),
            "message_count": len(messages),
            "signal_count": signal_total,
            "node_count": len(network.get("nodes") or []),
            "cycle_times_ms": cycles,
        })

    return {
        "success": True,
        "bundle_path": str(path),
        "format": data.get("format"),
        "version": data.get("version"),
        "source": data.get("source"),
        "generated_at": data.get("generated_at"),
        "network_count": len(networks),
        "networks": networks,
    }


def build_dbc_from_network_json(
    bundle_path: str,
    output_path: str,
    network: str | None = None,
    allow_duplicate_ids: bool = False,
    dry_run: bool = False,
) -> dict:
    """Generate Vector-compatible `.dbc` file(s) from a CAN network bundle.

    One network becomes one DBC, because a DBC describes a single bus.
      * bundle with one network, or `network` given -> `output_path` is the file.
      * several networks and no `network` -> `output_path` is a directory and
        one `<name>.dbc` is written per network.
    """
    data, _ = _load_bundle(bundle_path)
    all_networks = data["networks"]

    if network:
        selected = [n for n in all_networks if str(n.get("name", "")) == network]
        if not selected:
            available = [str(n.get("name")) for n in all_networks]
            raise CanMcpError(
                "NETWORK_NOT_FOUND", f"No network named '{network}' in the bundle.",
                f"Available networks: {available}.")
    else:
        selected = all_networks

    multi = len(selected) > 1
    out_root = resolve_workspace_path(output_path)

    results = []
    for net in selected:
        db, report = _build_network(net, allow_duplicate_ids)
        db.refresh()
        text = db.as_dbc_string()

        problems = _verify_round_trip(text, report["message_count"], report["signal_count"])
        if problems:
            raise CanMcpError(
                "DBC_WRITE_UNVERIFIED",
                f"Generated DBC for '{report['network']}' failed its own read-back check: "
                + "; ".join(problems),
                "This is a bug in the generator; please report the bundle that triggered it.")

        if multi:
            target = out_root / f"{report['network']}.dbc"
        else:
            target = out_root
        target.parent.mkdir(parents=True, exist_ok=True)

        backup = None
        if not dry_run:
            backup = transactions.write_text_atomically(text, target)

        report.update({
            "output_path": str(target),
            "backup_path": str(backup) if backup else None,
            "bytes": len(text.encode("utf-8")),
        })
        results.append(report)

    return {
        "success": True,
        "dry_run": dry_run,
        "written": [r["output_path"] for r in results],
        "networks": results,
        "message": (
            f"{'Would write' if dry_run else 'Wrote'} {len(results)} DBC file(s) from "
            f"'{bundle_path}'."
        ),
    }
