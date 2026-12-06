"""FastMCP entry point & tool registration."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from can_mcp.config import MAX_RESPONSE_CHARS
from can_mcp.engines import dbc_engine, health_engine, network_json, protocol_engine, trace_engine
from can_mcp.models.errors import response_dict_from_exception

mcp = FastMCP("can-engineering-mcp")


def _safe_call(func, *args, **kwargs) -> dict:
    try:
        return func(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - tool boundary must never raise
        return response_dict_from_exception(exc)


@mcp.tool()
def inspect_database_summary(dbc_path: str) -> dict:
    """Protocol type, baudrate, ECU/message/signal counts, and node matrix."""
    return _safe_call(dbc_engine.inspect_database_summary, dbc_path)


@mcp.tool()
def search_database(dbc_path: str, query: str, search_type: str = "all", max_results: int = 25) -> dict:
    """Case-insensitive fuzzy/substring search across messages, signals, IDs, units, comments, and value tables."""
    return _safe_call(dbc_engine.search_database, dbc_path, query, search_type, max_results)


@mcp.tool()
def visualize_frame_layout(dbc_path: str, frame_id_or_name: str) -> dict:
    """ASCII bit/byte grid showing exact Intel/Motorola signal occupancy for one frame."""
    return _safe_call(dbc_engine.visualize_frame_layout, dbc_path, frame_id_or_name)


@mcp.tool()
def validate_database_integrity(dbc_path: str) -> dict:
    """Detect bit overlaps, DLC violations, invalid DLC sizes, duplicate names, and bad min/max/scale."""
    return _safe_call(dbc_engine.validate_database_integrity, dbc_path)


@mcp.tool()
def manage_ecu_node(dbc_path: str, action: str, node_name: str, comment: str = "", new_name: str | None = None, dry_run: bool = False) -> dict:
    """Add, rename, or delete an ECU node (BU_), updating sender/receiver references."""
    return _safe_call(dbc_engine.manage_ecu_node, dbc_path, action, node_name, comment, new_name, dry_run)


@mcp.tool()
def upsert_dbc_message(
    dbc_path: str, frame_id: int, name: str, dlc: int, sender: str,
    is_extended: bool = False, is_fd: bool = False, cycle_time_ms: int | None = None,
    comment: str = "", dry_run: bool = False,
) -> dict:
    """Create or update a CAN/CAN FD frame, writing GenMsgCycleTime and VFrameFormat attributes."""
    return _safe_call(
        dbc_engine.upsert_dbc_message, dbc_path, frame_id, name, dlc, sender,
        is_extended, is_fd, cycle_time_ms, comment, dry_run,
    )


@mcp.tool()
def delete_dbc_message(dbc_path: str, frame_id_or_name: str, dry_run: bool = False) -> dict:
    """Remove a frame cleanly from the database."""
    return _safe_call(dbc_engine.delete_dbc_message, dbc_path, frame_id_or_name, dry_run)


@mcp.tool()
def add_or_update_signal(
    dbc_path: str, message_id_or_name: str, signal_name: str, length: int,
    start_bit: int | None = None, auto_pack: bool = False, byte_order: str = "little_endian",
    is_signed: bool = False, scale: float = 1.0, offset: float = 0.0,
    min_val: float | None = None, max_val: float | None = None, unit: str = "",
    receivers: list[str] | None = None, mux_is_switch: bool = False, mux_value: int | None = None,
    value_table: dict[int, str] | None = None, dry_run: bool = False,
) -> dict:
    """Create or update a signal; auto_pack=True finds the first free bit block. Rejects bit-overlapping writes."""
    return _safe_call(
        dbc_engine.add_or_update_signal, dbc_path, message_id_or_name, signal_name, length,
        start_bit, auto_pack, byte_order, is_signed, scale, offset, min_val, max_val, unit,
        receivers, mux_is_switch, mux_value, value_table, dry_run,
    )


@mcp.tool()
def delete_dbc_signal(dbc_path: str, message_id_or_name: str, signal_name: str, dry_run: bool = False) -> dict:
    """Delete a signal and its associated value table/attribute entries."""
    return _safe_call(dbc_engine.delete_dbc_signal, dbc_path, message_id_or_name, signal_name, dry_run)


@mcp.tool()
def generate_database_from_template(
    output_path: str, template_type: str, baudrate: int = 500_000,
    node_names: list[str] | None = None, dry_run: bool = False,
) -> dict:
    """Generate a clean-room baseline, J1939, CANopen CiA301, or UDS/ISO-TP skeleton .dbc from scratch."""
    return _safe_call(dbc_engine.generate_database_from_template, output_path, template_type, baudrate, node_names, dry_run)


@mcp.tool()
def convert_database_format(input_path: str, output_path: str, target_format: str | None = None, dry_run: bool = False) -> dict:
    """Convert between .dbc/.dbf/.arxml/.kcd/.sym/.xlsx (via canmatrix) and report any attribute loss."""
    return _safe_call(dbc_engine.convert_database_format, input_path, output_path, target_format, dry_run)


@mcp.tool()
def diff_databases(db_path_a: str, db_path_b: str) -> dict:
    """Structured engineering changelog between two databases of any supported format: added/removed messages and signals, bit shifts, scaling/offset changes, and cycle-time changes."""
    return _safe_call(dbc_engine.diff_databases, db_path_a, db_path_b)


@mcp.tool()
def summarize_trace_log(log_path: str, dbc_path: str | None = None, max_chars: int = MAX_RESPONSE_CHARS) -> dict:
    """Stream a .asc/.blf/.trc/.log/.csv/.parquet trace and return duration, frame/error counts, channels, and a per-arbitration-ID summary table (count, Δt stats, DLC, payload entropy)."""
    return _safe_call(trace_engine.summarize_trace_log, log_path, dbc_path, max_chars)


@mcp.tool()
def query_decoded_signals(
    log_path: str, dbc_path: str, signal_names: list[str],
    start_time: float | None = None, end_time: float | None = None,
    max_rows: int = 100, aggregation: str = "summary", max_chars: int = MAX_RESPONSE_CHARS,
) -> dict:
    """Decode requested signals across a trace; aggregation='summary' returns min/max/mean/std/anomalies plus a downsampled time series, otherwise up to max_rows raw decoded rows."""
    return _safe_call(trace_engine.query_decoded_signals, log_path, dbc_path, signal_names, start_time, end_time, max_rows, aggregation, max_chars)


@mcp.tool()
def filter_and_export_trace(
    input_log_path: str, output_path: str, dbc_path: str | None = None,
    include_ids: list[str] | None = None, exclude_ids: list[str] | None = None,
    time_range: tuple[float, float] | None = None, signal_condition: str | None = None,
    dry_run: bool = False, uds_services: list[str] | None = None, time_relative: bool = False,
) -> dict:
    """Stream-filter a trace by arbitration ID, time range, UDS service, and/or a decoded signal_condition expression, writing matches to .blf/.asc/.trc/.log/.csv/.parquet. uds_services accepts IDs or names (e.g. ['0x36'] or ['TransferData','RequestDownload']) and keeps whole ISO-TP messages including their consecutive frames. Set time_relative=True to give time_range as seconds from the start of the log instead of absolute epoch."""
    return _safe_call(
        trace_engine.filter_and_export_trace, input_log_path, output_path, dbc_path,
        include_ids, exclude_ids, time_range, signal_condition, dry_run, uds_services, time_relative,
    )


@mcp.tool()
def extract_uds_diagnostic_transcript(
    log_path: str, request_id: str | None = None, response_id: str | None = None,
    export_filtered_log_path: str | None = None, max_chars: int = MAX_RESPONSE_CHARS,
    ecu_address: str | None = None, tester_address: str | None = None,
) -> dict:
    """Reassemble ISO-TP (SF/FF/FC/CF) diagnostic sessions and decode UDS requests/responses, NRCs, and security-access lockouts. Identify the conversation by ecu_address (e.g. '0x31', using ISO 15765-4 normal fixed addressing), or by explicit request_id+response_id."""
    return _safe_call(
        protocol_engine.extract_uds_diagnostic_transcript, log_path, request_id, response_id,
        export_filtered_log_path, max_chars, ecu_address, tester_address,
    )


@mcp.tool()
def discover_diagnostic_addressing(log_path: str, max_chars: int = MAX_RESPONSE_CHARS) -> dict:
    """Auto-detect the diagnostic conversations in a trace: every tester<->ECU pair with its request/response IDs and frame counts, under ISO 15765-4 29-bit normal-fixed (0x18DA<target><source>) and 11-bit standard addressing. Use this when you don't already know the IDs."""
    return _safe_call(protocol_engine.discover_diagnostic_addressing, log_path, max_chars)


@mcp.tool()
def index_diagnostic_sessions(
    log_path: str, ecu_address: str | None = None, request_id: str | None = None,
    response_id: str | None = None, tester_address: str | None = None,
    session_gap_seconds: float = 5.0, max_chars: int = MAX_RESPONSE_CHARS,
) -> dict:
    """Index the diagnostic sessions in a trace: per ECU, when each session ran (absolute and relative timestamps), which UDS services were requested, how any software download went (blocks/bytes/block size/outcome), and which negative responses were flash-blocking vs routine probe rejections. Auto-discovers ECUs when none is specified."""
    return _safe_call(
        protocol_engine.index_diagnostic_sessions, log_path, ecu_address, request_id,
        response_id, tester_address, session_gap_seconds, max_chars,
    )


@mcp.tool()
def export_transferred_data(
    log_path: str, output_path: str, ecu_address: str | None = None,
    request_id: str | None = None, response_id: str | None = None, tester_address: str | None = None,
) -> dict:
    """Reassemble the bytes delivered by UDS TransferData (0x36) into a binary file — the firmware/calibration image as the ECU received it — with SHA-256, per-RequestDownload segment map, and block-sequence integrity check, for checksumming or comparison against the source image."""
    return _safe_call(
        protocol_engine.export_transferred_data, log_path, output_path, ecu_address,
        request_id, response_id, tester_address,
    )


@mcp.tool()
def reassemble_j1939_multipacket(log_path: str, max_chars: int = MAX_RESPONSE_CHARS) -> dict:
    """Reassemble J1939 BAM/CMDT transport-protocol sessions (PGN 0xEC00/0xEB00) into complete multi-byte PGN payloads."""
    return _safe_call(protocol_engine.reassemble_j1939_multipacket, log_path, max_chars)


@mcp.tool()
def analyze_bus_health_and_faults(
    log_path: str, dbc_path: str | None = None,
    nominal_baudrate: int = 500_000, fd_data_baudrate: int = 2_000_000,
    max_chars: int = MAX_RESPONSE_CHARS,
) -> dict:
    """Diagnose bus load/microbursts, error storms & Bus-Off transitions, cycle-time jitter/missing-frame/babbling-node faults, and alive-counter skips/freezes, with root-cause advisories."""
    return _safe_call(health_engine.analyze_bus_health_and_faults, log_path, dbc_path, nominal_baudrate, fd_data_baudrate, max_chars)


@mcp.tool()
def reverse_engineer_unknown_frames(
    log_path: str, dbc_path: str | None = None, target_frame_id: str | None = None,
    max_chars: int = MAX_RESPONSE_CHARS,
) -> dict:
    """Classify undocumented payload bitfields (constant masks, alive counters, checksum candidates, continuous physical signals, discrete flags). Pass target_frame_id to also get a draft candidate DBC for that frame."""
    return _safe_call(health_engine.reverse_engineer_unknown_frames, log_path, dbc_path, target_frame_id, max_chars)


@mcp.tool()
def inspect_network_bundle(bundle_path: str) -> dict:
    """Summarize a CAN network bundle (the open JSON interchange format) without writing anything: networks, bit rates, bus types, message/signal/node counts and the distinct cycle times present."""
    return _safe_call(network_json.inspect_network_bundle, bundle_path)


@mcp.tool()
def build_dbc_from_network_json(
    bundle_path: str, output_path: str, network: str | None = None,
    allow_duplicate_ids: bool = False, dry_run: bool = False,
) -> dict:
    """Generate Vector-compatible .dbc file(s) from a CAN network bundle JSON document, carrying network name, bit rate, bus type, per-message cycle time and send type, node topology, bit-exact signal layout and value tables. One network becomes one DBC; with several networks and no `network` argument, output_path is treated as a directory. Rejects overlapping signals, out-of-range IDs and duplicate arbitration IDs, and verifies the generated file parses back before committing it."""
    return _safe_call(network_json.build_dbc_from_network_json, bundle_path, output_path, network, allow_duplicate_ids, dry_run)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
