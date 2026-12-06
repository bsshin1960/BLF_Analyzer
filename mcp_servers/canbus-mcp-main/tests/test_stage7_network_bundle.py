"""Stage 7: CAN network bundle (JSON) -> Vector DBC.

Fixtures are generated in-memory. The shapes exercised here (J1939 29-bit IDs,
a 64-bit payload tiled by five signals of 8/4/4/16/32 bits, per-bus bit rates
of 250k/500k/1M) mirror what a real vehicle network export looks like, but no
proprietary content is used or bundled.
"""
from __future__ import annotations

import json

import cantools
import pytest

from can_mcp.engines import network_json


def _signal(name, start, length, **kw):
    sig = {"name": name, "start_bit": start, "length": length}
    sig.update(kw)
    return sig


def _network_identification_message():
    return {
        "name": "NetworkIdentification",
        "id": 0x18FFD921,
        "is_extended": True,
        "dlc": 8,
        "cycle_time_ms": 1000,
        "send_type": "Cyclic",
        "senders": ["VIC"],
        "comment": "Network identification frame",
        "signals": [
            _signal("Bus_ID", 0, 8, unit="", receivers=["Logger"]),
            _signal("Bus_Counter", 8, 4),
            _signal("Bus_Speed", 12, 4),
            _signal("Node_Hardware_ID", 16, 16),
            _signal("Bus_ASCII_Tag", 32, 32),
        ],
    }


def _bundle(**overrides):
    bundle = {
        "format": "can-network-bundle",
        "version": "1.0",
        "source": "unit-test",
        "networks": [
            {
                "name": "DCAN",
                "baudrate": 1000000,
                "bus_type": "CAN",
                "comment": "Diagnostic CAN",
                "nodes": [{"name": "VIC"}, {"name": "Logger"}],
                "messages": [_network_identification_message()],
            }
        ],
    }
    bundle.update(overrides)
    return bundle


def _write(tmp_path, bundle, name="bundle.json"):
    path = tmp_path / name
    path.write_text(json.dumps(bundle), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# happy path
# ---------------------------------------------------------------------------

def test_builds_loadable_dbc_with_exact_bit_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    src = _write(tmp_path, _bundle())
    out = str(tmp_path / "DCAN.dbc")

    result = network_json.build_dbc_from_network_json(src, out)
    assert result["success"] is True
    assert result["networks"][0]["message_count"] == 1
    assert result["networks"][0]["signal_count"] == 5

    db = cantools.database.load_file(out)
    assert len(db.messages) == 1

    message = db.messages[0]
    assert message.name == "NetworkIdentification"
    assert message.frame_id == 0x18FFD921
    assert message.is_extended_frame is True
    assert message.length == 8
    assert message.cycle_time == 1000
    assert "VIC" in message.senders

    layout = {s.name: (s.start, s.length) for s in message.signals}
    assert layout == {
        "Bus_ID": (0, 8),
        "Bus_Counter": (8, 4),
        "Bus_Speed": (12, 4),
        "Node_Hardware_ID": (16, 16),
        "Bus_ASCII_Tag": (32, 32),
    }
    # The five signals tile the frame exactly.
    assert sum(length for _, length in layout.values()) == 64


def test_writes_network_metadata_dbc_cannot_otherwise_carry(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    src = _write(tmp_path, _bundle())
    out = str(tmp_path / "DCAN.dbc")
    network_json.build_dbc_from_network_json(src, out)

    text = (tmp_path / "DCAN.dbc").read_text(encoding="utf-8")
    assert '"Baudrate" INT' in text
    assert 'BA_ "Baudrate" 1000000;' in text
    assert 'BA_ "BusType" "CAN";' in text
    assert 'BA_DEF_ BO_  "GenMsgCycleTime" INT' in text
    assert 'BA_ "GenMsgCycleTime" BO_ ' in text
    assert "Cyclic" in text
    # Nodes and comments survive.
    assert "BU_: VIC Logger" in text or "BU_: Logger VIC" in text
    assert "Network identification frame" in text


def test_round_trips_through_cantools_and_canmatrix(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    src = _write(tmp_path, _bundle())
    out = str(tmp_path / "DCAN.dbc")
    network_json.build_dbc_from_network_json(src, out)

    # cantools is what most Python tooling uses...
    db = cantools.database.load_file(out)
    decoded = db.decode_message(
        0x18FFD921, db.encode_message(0x18FFD921, {
            "Bus_ID": 7, "Bus_Counter": 3, "Bus_Speed": 2,
            "Node_Hardware_ID": 4660, "Bus_ASCII_Tag": 305419896,
        }))
    assert decoded["Bus_ID"] == 7
    assert decoded["Node_Hardware_ID"] == 4660
    assert decoded["Bus_ASCII_Tag"] == 305419896

    # ...canmatrix is the path to Vector-family formats.
    import canmatrix.formats
    matrices = canmatrix.formats.loadp(out, import_type="dbc")
    matrix = next(iter(matrices.values()))
    assert len(matrix.frames) == 1


# ---------------------------------------------------------------------------
# multi-network
# ---------------------------------------------------------------------------

def test_one_dbc_per_network_with_distinct_baudrates(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    for name, baud in (("PCAN", 250000), ("XCAN", 500000)):
        network = json.loads(json.dumps(bundle["networks"][0]))
        network["name"] = name
        network["baudrate"] = baud
        bundle["networks"].append(network)
    src = _write(tmp_path, bundle)

    result = network_json.build_dbc_from_network_json(src, str(tmp_path / "out"))
    assert len(result["written"]) == 3

    for name, baud in (("DCAN", 1000000), ("PCAN", 250000), ("XCAN", 500000)):
        text = (tmp_path / "out" / f"{name}.dbc").read_text(encoding="utf-8")
        assert f'BA_ "Baudrate" {baud};' in text
        assert cantools.database.load_file(tmp_path / "out" / f"{name}.dbc").messages


def test_single_network_can_be_selected_by_name(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    second = json.loads(json.dumps(bundle["networks"][0]))
    second["name"] = "PCAN"
    bundle["networks"].append(second)
    src = _write(tmp_path, bundle)

    result = network_json.build_dbc_from_network_json(src, str(tmp_path / "just_pcan.dbc"),
                                                      network="PCAN")
    assert result["networks"][0]["network"] == "PCAN"
    assert (tmp_path / "just_pcan.dbc").exists()

    with pytest.raises(Exception) as exc:
        network_json.build_dbc_from_network_json(src, str(tmp_path / "x.dbc"), network="NOPE")
    assert "NETWORK_NOT_FOUND" in getattr(exc.value, "error_code", "")


# ---------------------------------------------------------------------------
# names, validation, guard rails
# ---------------------------------------------------------------------------

def test_sanitizes_names_that_are_not_c_identifiers(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    bundle["networks"][0]["name"] = "MCAN1 (MUX5-B)"
    bundle["networks"][0]["messages"][0]["name"] = "Network Identification!"
    src = _write(tmp_path, bundle)

    result = network_json.build_dbc_from_network_json(src, str(tmp_path / "o.dbc"))
    report = result["networks"][0]
    assert report["network"] == "MCAN1_MUX5_B_"
    renamed = {r["from"]: r["to"] for r in report["renamed"]}
    assert renamed["MCAN1 (MUX5-B)"] == "MCAN1_MUX5_B_"
    assert renamed["Network Identification!"] == "Network_Identification_"

    db = cantools.database.load_file(tmp_path / "o.dbc")
    assert db.messages[0].name == "Network_Identification_"


def test_rejects_overlapping_signals(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    bundle["networks"][0]["messages"][0]["signals"] = [
        _signal("A", 0, 8),
        _signal("B", 4, 8),   # collides with A on bits 4..7
    ]
    src = _write(tmp_path, bundle)

    with pytest.raises(Exception) as exc:
        network_json.build_dbc_from_network_json(src, str(tmp_path / "o.dbc"))
    assert getattr(exc.value, "error_code", "") == "SIGNAL_BIT_OVERLAP"
    assert "conflict_layout" in getattr(exc.value, "extra", {})


def test_rejects_signal_past_end_of_frame(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    bundle["networks"][0]["messages"][0]["dlc"] = 2
    bundle["networks"][0]["messages"][0]["signals"] = [_signal("Wide", 0, 32)]
    src = _write(tmp_path, bundle)

    with pytest.raises(Exception) as exc:
        network_json.build_dbc_from_network_json(src, str(tmp_path / "o.dbc"))
    assert getattr(exc.value, "error_code", "") == "SIGNAL_EXCEEDS_DLC"


def test_rejects_duplicate_arbitration_ids_unless_allowed(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    clone = json.loads(json.dumps(bundle["networks"][0]["messages"][0]))
    clone["name"] = "NetworkIdentification_Copy"
    bundle["networks"][0]["messages"].append(clone)
    src = _write(tmp_path, bundle)

    with pytest.raises(Exception) as exc:
        network_json.build_dbc_from_network_json(src, str(tmp_path / "o.dbc"))
    assert getattr(exc.value, "error_code", "") == "DUPLICATE_FRAME_ID"

    result = network_json.build_dbc_from_network_json(
        src, str(tmp_path / "o.dbc"), allow_duplicate_ids=True)
    assert any("duplicate" in w.lower() for w in result["networks"][0]["warnings"])


def test_rejects_id_outside_its_declared_range(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    bundle["networks"][0]["messages"][0]["id"] = 0x800
    bundle["networks"][0]["messages"][0]["is_extended"] = False
    src = _write(tmp_path, bundle)

    with pytest.raises(Exception) as exc:
        network_json.build_dbc_from_network_json(src, str(tmp_path / "o.dbc"))
    assert getattr(exc.value, "error_code", "") == "BUNDLE_INVALID"


def test_rejects_wrong_format_or_version(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    src = _write(tmp_path, {"format": "something-else", "version": "1.0", "networks": [{}]})
    with pytest.raises(Exception) as exc:
        network_json.inspect_network_bundle(src)
    assert getattr(exc.value, "error_code", "") == "BUNDLE_INVALID"

    src2 = _write(tmp_path, _bundle(version="99.0"), name="v99.json")
    with pytest.raises(Exception) as exc:
        network_json.inspect_network_bundle(src2)
    assert getattr(exc.value, "error_code", "") == "BUNDLE_VERSION_UNSUPPORTED"


# ---------------------------------------------------------------------------
# signal detail
# ---------------------------------------------------------------------------

def test_carries_scaling_units_value_tables_and_byte_order(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    bundle = _bundle()
    bundle["networks"][0]["messages"][0]["signals"] = [
        # Motorola start bit is the MSB position in DBC sawtooth numbering, so
        # a 16-bit signal over bytes 0-1 starts at 7.
        _signal("Speed", 7, 16, factor=0.125, offset=-40.0, unit="km/h",
                minimum=-40.0, maximum=8151.875, byte_order="motorola", is_signed=True),
        _signal("Gear", 16, 4, value_table={"0": "Neutral", "1": "Drive", "2": "Reverse"}),
    ]
    src = _write(tmp_path, bundle)
    network_json.build_dbc_from_network_json(src, str(tmp_path / "o.dbc"))

    db = cantools.database.load_file(tmp_path / "o.dbc")
    speed = db.get_message_by_name("NetworkIdentification").get_signal_by_name("Speed")
    assert speed.scale == 0.125
    assert speed.offset == -40.0
    assert speed.unit == "km/h"
    assert speed.is_signed is True
    assert speed.byte_order == "big_endian"

    gear = db.get_message_by_name("NetworkIdentification").get_signal_by_name("Gear")
    assert gear.choices[0] == "Neutral"
    assert gear.choices[2] == "Reverse"


def test_dry_run_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    src = _write(tmp_path, _bundle())
    out = tmp_path / "nope.dbc"

    result = network_json.build_dbc_from_network_json(src, str(out), dry_run=True)
    assert result["dry_run"] is True
    assert not out.exists()


def test_inspect_summarizes_without_writing(tmp_path, monkeypatch):
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    src = _write(tmp_path, _bundle())

    summary = network_json.inspect_network_bundle(src)
    assert summary["network_count"] == 1
    net = summary["networks"][0]
    assert net["name"] == "DCAN"
    assert net["baudrate"] == 1000000
    assert net["message_count"] == 1
    assert net["signal_count"] == 5
    assert net["cycle_times_ms"] == [1000]


def test_summary_reads_the_standard_baudrate_attribute(tmp_path, monkeypatch):
    """A DBC that carries only the standard BA_ "Baudrate" must report its bit
    rate. inspect_database_summary used to look exclusively at "BusSpeed", a
    convention private to this server's templates, so every third-party
    database reported baudrate null."""
    monkeypatch.setenv("CAN_MCP_WORKSPACE_ROOT", str(tmp_path))
    from can_mcp.engines import dbc_engine

    src = _write(tmp_path, _bundle())
    out = tmp_path / "DCAN.dbc"
    network_json.build_dbc_from_network_json(src, str(out))

    # Strip BusSpeed entirely, leaving only the standard attribute.
    text = out.read_text(encoding="utf-8")
    text = chr(10).join(l for l in text.splitlines() if "BusSpeed" not in l)
    out.write_text(text, encoding="utf-8")
    assert "BusSpeed" not in out.read_text(encoding="utf-8")
    assert 'BA_ "Baudrate" 1000000;' in out.read_text(encoding="utf-8")

    summary = dbc_engine.inspect_database_summary("DCAN.dbc")
    assert summary["baudrate"] == 1000000
