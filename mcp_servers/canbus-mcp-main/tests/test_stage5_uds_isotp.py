"""Stage 5 Test & Validation Gate (REQUIREMENTS.md section 4, Stage 5.2)."""
from __future__ import annotations

import pytest

from can_mcp.engines import protocol_engine
from tests.fixtures import generator


@pytest.fixture()
def scratch_path():
    paths = []

    def _make(name: str):
        path = generator.FIXTURES_DIR / name
        paths.append(path)
        return path

    yield _make
    for path in paths:
        if path.exists():
            path.unlink()


class TestGate5_1_IsoTpReassembly:
    """Gate 5.1: Feed a synthetic .asc trace containing a 64-byte
    ReadDataByIdentifier (0x22 F1 90) VIN/calibration read split across 1
    First Frame, 1 Flow Control, and 9 Consecutive Frames. Verify complete
    payload reassembly.
    """

    def test_full_64_byte_payload_is_reassembled(self, scratch_path):
        path = scratch_path("isotp_long_read.asc")
        _, expected_payload = generator.generate_isotp_long_read_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))

        responses = [e for e in result["transcript"] if e["direction"] == "RESPONSE"]
        assert len(responses) == 1
        response = responses[0]
        assert response["type"] == "POSITIVE_RESPONSE"
        assert response["service"] == "ReadDataByIdentifier"
        assert response["raw"] == expected_payload.hex().upper()
        assert len(expected_payload) == 64

    def test_flow_control_and_nine_consecutive_frames_observed(self, scratch_path):
        path = scratch_path("isotp_long_read2.asc")
        generator.generate_isotp_long_read_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        counts = result["isotp_frame_counts"]

        assert counts["FIRST_FRAME"] == 1
        assert counts["FLOW_CONTROL"] == 1
        # 9 Consecutive Frames were sent; the 9th completes the message (so it
        # is counted as COMPLETE, not CONSECUTIVE_FRAME), leaving 8 here.
        assert counts["CONSECUTIVE_FRAME"] == 8
        assert result["isotp_anomaly_count"] == 0
        assert result["isotp_anomalies"] == []

    def test_initial_request_is_decoded(self, scratch_path):
        path = scratch_path("isotp_long_read3.asc")
        generator.generate_isotp_long_read_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        requests = [e for e in result["transcript"] if e["direction"] == "REQUEST"]
        assert len(requests) == 1
        assert requests[0]["service"] == "ReadDataByIdentifier"
        assert requests[0]["raw"] == "22F190"


class TestGate5_2_SecurityAccessAndNrc:
    """Gate 5.2: Feed a trace simulating a failed 0x27 Security Access
    handshake (seed -> bad key -> InvalidKey -> ExceededNumberOfAttempts).
    Verify the transcript flags the exact security lockout sequence.
    """

    def test_security_lockout_detected(self, scratch_path):
        path = scratch_path("security_access_failure.blf")
        generator.generate_security_access_failure_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        assert result["security_lockout_detected"] is True

    def test_exact_failure_sequence_order_and_codes(self, scratch_path):
        path = scratch_path("security_access_failure2.blf")
        generator.generate_security_access_failure_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        events = result["security_events"]
        assert [e["nrc_name"] for e in events] == ["InvalidKey", "ExceededNumberOfAttempts"]
        assert events[0]["timestamp"] < events[1]["timestamp"]

    def test_full_transcript_matches_handshake_steps(self, scratch_path):
        path = scratch_path("security_access_failure3.blf")
        generator.generate_security_access_failure_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        transcript = result["transcript"]
        assert [e["type"] for e in transcript] == [
            "REQUEST", "POSITIVE_RESPONSE", "REQUEST", "NEGATIVE_RESPONSE", "NEGATIVE_RESPONSE",
        ]
        assert all(e["service"] == "SecurityAccess" for e in transcript)
        assert transcript[3]["nrc_name"] == "InvalidKey"
        assert transcript[4]["nrc_name"] == "ExceededNumberOfAttempts"


class TestGate5_3_IsoTpSequenceFault:
    """Gate 5.3: Inject a dropped Consecutive Frame (SN jumping from 2 to 4)
    and verify the engine reports an ISOTP_SEQUENCE_ERROR at the exact
    timestamp.
    """

    def test_sequence_error_reported_at_exact_timestamp(self, scratch_path):
        path = scratch_path("isotp_sequence_error.blf")
        _, expected_error_timestamp = generator.generate_isotp_sequence_error_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        sequence_errors = [e for e in result["isotp_anomalies"] if e["event"] == "ISOTP_SEQUENCE_ERROR"]

        assert result["isotp_anomaly_count"] == 1
        assert len(sequence_errors) == 1
        error = sequence_errors[0]
        assert error["timestamp"] == pytest.approx(expected_error_timestamp, abs=1e-6)
        assert error["expected_sn"] == 3
        assert error["got_sn"] == 4

    def test_no_complete_message_after_dropped_frame(self, scratch_path):
        path = scratch_path("isotp_sequence_error2.blf")
        generator.generate_isotp_sequence_error_trace(path)

        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        assert result["transcript"] == []


class TestJ1939MultipacketReassembly:
    """Supplementary coverage for reassemble_j1939_multipacket (BAM)."""

    def test_bam_payload_reassembled_exactly(self, scratch_path):
        path = scratch_path("j1939_bam.blf")
        payload = b"HELLO-FROM-ECU1"
        _, expected_payload = generator.generate_j1939_bam_trace(path, payload=payload)

        result = protocol_engine.reassemble_j1939_multipacket(str(path))
        assert len(result["reassembled_messages"]) == 1
        message = result["reassembled_messages"][0]
        assert bytes.fromhex(message["payload_hex"]) == expected_payload
        assert message["mode"] == "BAM"
        assert message["pgn_hex"] == hex(generator.J1939_BAM_PGN)
        assert message["source_address_hex"] == hex(generator.J1939_BAM_SOURCE_ADDRESS)
        assert result["incomplete_sessions"] == []


class TestDiagnosticAddressingDiscovery:
    """ISO 15765-4 normal-fixed addressing: 0x18DA<target><source>, tester 0xF1."""

    @pytest.fixture()
    def two_ecu_path(self, scratch_path):
        path = scratch_path("two_ecu_diag.blf")
        generator.generate_multi_ecu_diagnostic_trace(path, ecu_addresses=(0x17, 0x31))
        return path

    def test_discovers_both_ecu_pairs_without_being_told_ids(self, two_ecu_path):
        result = protocol_engine.discover_diagnostic_addressing(str(two_ecu_path))
        found = {p["ecu_address_hex"]: p for p in result["diagnostic_pairs"]}
        assert set(found) == {"0x17", "0x31"}
        assert found["0x17"]["request_id_hex"] == "0x18da17f1"
        assert found["0x17"]["response_id_hex"] == "0x18daf117"
        assert found["0x31"]["request_id_hex"] == "0x18da31f1"
        assert all(p["tester_address_hex"] == "0xf1" for p in found.values())

    def test_ecu_address_resolves_to_the_right_id_pair(self):
        from can_mcp.utils import isotp
        assert isotp.physical_request_id(0x31) == 0x18DA31F1
        assert isotp.physical_response_id(0x31) == 0x18DAF131
        assert isotp.decode_fixed_addressing(0x18DA31F1) == ("physical", 0x31, 0xF1)
        assert isotp.decode_fixed_addressing(0x18DAF131) == ("physical", 0xF1, 0x31)
        assert isotp.decode_fixed_addressing(0x123) is None

    def test_transcript_accepts_ecu_address_instead_of_raw_ids(self, two_ecu_path):
        result = protocol_engine.extract_uds_diagnostic_transcript(str(two_ecu_path), ecu_address="0x31")
        assert result["request_ids"] == ["0x18da31f1"]
        assert result["response_ids"] == ["0x18daf131"]
        assert result["message_count"] > 0


class TestDiagnosticSessionIndex:
    """Sessions open on a TesterPresent and are cut at an idle gap, so
    periodic keep-alives inside a session don't fragment it."""

    @pytest.fixture()
    def session_path(self, scratch_path):
        path = scratch_path("session_index.blf")
        generator.generate_multi_ecu_diagnostic_trace(path, ecu_addresses=(0x17, 0x31))
        return path

    def test_indexes_one_session_per_ecu(self, session_path):
        result = protocol_engine.index_diagnostic_sessions(str(session_path))
        assert result["session_count"] == 2
        assert {s["ecu_address_hex"] for s in result["sessions"]} == {"0x17", "0x31"}

    def test_session_starts_with_tester_present(self, session_path):
        result = protocol_engine.index_diagnostic_sessions(str(session_path))
        assert all(s["started_by"] == "TesterPresent" for s in result["sessions"])

    def test_keep_alive_tester_present_does_not_split_session(self, session_path):
        # The fixture sends repeated TesterPresent keep-alives mid-session.
        result = protocol_engine.index_diagnostic_sessions(str(session_path))
        session = next(s for s in result["sessions"] if s["ecu_address_hex"] == "0x17")
        assert session["request_services"]["TesterPresent"] > 1
        assert result["session_count"] == 2  # still one session each, not one per keep-alive

    def test_reports_relative_offsets_as_well_as_epoch(self, session_path):
        result = protocol_engine.index_diagnostic_sessions(str(session_path))
        session = result["sessions"][0]
        assert session["start_offset_s"] < session["end_offset_s"]
        assert session["start_offset_s"] < 1.0          # relative to trace start
        assert session["start_timestamp"] > 1_000_000    # absolute epoch retained

    def test_download_summary_and_outcome(self, session_path):
        result = protocol_engine.index_diagnostic_sessions(str(session_path))
        session = next(s for s in result["sessions"] if s["ecu_address_hex"] == "0x17")
        download = session["download"]
        assert download is not None
        assert download["blocks"] == 6
        assert download["outcome"] == "COMPLETED"
        assert session["outcome"] == "COMPLETED"

    def test_routine_did_rejection_does_not_fail_a_good_download(self, scratch_path):
        """A tester probing optional DIDs gets RequestOutOfRange back; that
        must not mark a clean reflash as FAILED (it did, on a real trace)."""
        path = scratch_path("download_with_did_probe.blf")
        generator.generate_multi_ecu_diagnostic_trace(
            path, ecu_addresses=(0x17,), include_routine_did_rejection=True)
        result = protocol_engine.index_diagnostic_sessions(str(path))
        session = result["sessions"][0]
        assert session["routine_rejections"], "expected the routine DID rejection to be recorded"
        assert session["blocking_errors"] == []
        assert session["outcome"] == "COMPLETED"

    def test_negative_response_on_download_service_fails_it(self, scratch_path):
        path = scratch_path("download_blocked.blf")
        generator.generate_multi_ecu_diagnostic_trace(
            path, ecu_addresses=(0x17,), fail_download=True)
        result = protocol_engine.index_diagnostic_sessions(str(path))
        session = result["sessions"][0]
        assert session["blocking_errors"]
        assert session["outcome"] == "FAILED"


class TestTransferredDataExport:
    def test_exports_image_with_hash_and_integrity(self, scratch_path):
        path = scratch_path("fw_download.blf")
        _, expected_image = generator.generate_multi_ecu_diagnostic_trace(
            path, ecu_addresses=(0x17,), return_image=True)
        out = scratch_path("fw_image.bin")

        result = protocol_engine.export_transferred_data(str(path), str(out), ecu_address="0x17")
        assert result["total_bytes"] == len(expected_image)
        assert out.read_bytes() == expected_image
        assert result["image_complete"] is True
        assert result["sequence_break_count"] == 0
        import hashlib
        assert result["sha256"] == hashlib.sha256(expected_image).hexdigest()

    def test_block_counter_wrap_is_not_a_sequence_break(self, scratch_path):
        """blockSequenceCounter wraps 0xFF -> 0x00 per ISO 14229-1; treating
        that as corruption falsely failed a 481-block real image."""
        path = scratch_path("fw_wrap.blf")
        generator.generate_multi_ecu_diagnostic_trace(
            path, ecu_addresses=(0x17,), block_count=300)
        out = scratch_path("fw_wrap.bin")
        result = protocol_engine.export_transferred_data(str(path), str(out), ecu_address="0x17")
        assert result["block_count"] == 300        # wraps past 0xFF
        assert result["sequence_break_count"] == 0
        assert result["image_complete"] is True

    def test_multi_segment_download_is_reported_as_segments(self, scratch_path):
        path = scratch_path("fw_segments.blf")
        generator.generate_multi_ecu_diagnostic_trace(
            path, ecu_addresses=(0x17,), download_segments=3, block_count=4)
        out = scratch_path("fw_segments.bin")
        result = protocol_engine.export_transferred_data(str(path), str(out), ecu_address="0x17")
        assert result["segment_count"] == 3
        assert result["sequence_break_count"] == 0
        assert result["note"] is not None
        offsets = [s["start_byte_offset"] for s in result["segments"]]
        assert offsets == sorted(offsets)

    def test_missing_transfer_data_raises_structured_error(self, scratch_path):
        from can_mcp.models.errors import CanMcpError
        path = scratch_path("no_download.blf")
        generator.generate_multi_ecu_diagnostic_trace(path, ecu_addresses=(0x17,), block_count=0)
        with pytest.raises(CanMcpError) as excinfo:
            protocol_engine.export_transferred_data(
                str(path), str(scratch_path("nope.bin")), ecu_address="0x17")
        assert excinfo.value.error_code == "NO_TRANSFER_DATA_FOUND"


class TestLargeTransferGuardrailRegression:
    """Regression for a bug found analyzing a real ECU reflash trace: the tool
    emitted one verbose JSON entry per Consecutive Frame and dumped each
    multi-KB payload twice (in both `raw` and `data`) un-truncated. A
    10-second sample of a real firmware download produced 2.36M characters
    and crashed the MCP transport outright.
    """

    @pytest.fixture()
    def big_transfer_path(self, scratch_path):
        path = scratch_path("big_transfer_download.blf")
        generator.generate_isotp_firmware_download_trace(path, block_count=40, block_size=4095)
        return path

    def test_response_stays_within_char_budget(self, big_transfer_path):
        import json
        result = protocol_engine.extract_uds_diagnostic_transcript(
            str(big_transfer_path), request_id=hex(generator.ISOTP_REQUEST_ID),
            response_id=hex(generator.ISOTP_RESPONSE_ID),
        )
        assert len(json.dumps(result)) <= 16_000

    def test_consecutive_frames_are_counted_not_itemized(self, big_transfer_path):
        result = protocol_engine.extract_uds_diagnostic_transcript(
            str(big_transfer_path), request_id=hex(generator.ISOTP_REQUEST_ID),
            response_id=hex(generator.ISOTP_RESPONSE_ID),
        )
        # Thousands of routine consecutive frames must be an aggregate count,
        # never one dict each.
        assert result["isotp_frame_counts"]["CONSECUTIVE_FRAME"] > 1000
        assert result["isotp_anomalies"] == []
        assert result["isotp_anomaly_count"] == 0

    def test_large_payloads_are_previewed_with_true_length(self, big_transfer_path):
        result = protocol_engine.extract_uds_diagnostic_transcript(
            str(big_transfer_path), request_id=hex(generator.ISOTP_REQUEST_ID),
            response_id=hex(generator.ISOTP_RESPONSE_ID),
        )
        transfers = [e for e in result["transcript"] if e.get("service") == "TransferData"
                     and e["direction"] == "REQUEST"]
        assert transfers, "expected TransferData requests in the transcript"
        entry = transfers[0]
        assert entry["length_bytes"] == 4095          # true size still reported
        assert "(+" in entry["raw"]                    # but hex is previewed
        assert len(entry["raw"]) < 400

    def test_j1939_reassembly_is_also_bounded(self, scratch_path):
        import json
        path = scratch_path("j1939_many_sessions.blf")
        generator.generate_j1939_bam_trace(path, payload=b"X" * 1400, session_count=200)

        result = protocol_engine.reassemble_j1939_multipacket(str(path))
        assert result["message_count"] == 200           # true total preserved
        assert len(json.dumps(result)) <= 16_000        # but response bounded
        assert result["truncated"] is True
        # Large reassembled payloads are previewed, not dumped in full.
        assert "(+" in result["reassembled_messages"][0]["payload_hex"]

    def test_small_payloads_are_still_verbatim(self, scratch_path):
        path = scratch_path("isotp_short_read.asc")
        _, expected_payload = generator.generate_isotp_long_read_trace(path)
        result = protocol_engine.extract_uds_diagnostic_transcript(str(path))
        response = next(e for e in result["transcript"] if e["direction"] == "RESPONSE")
        # 64-byte payload is under the preview threshold: unchanged, exact.
        assert response["raw"] == expected_payload.hex().upper()
        assert response["length_bytes"] == 64
