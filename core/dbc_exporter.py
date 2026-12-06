"""Vector CANalyzer / Vehicle Spy compatible DBC generator for confirmed CAN signals."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass


@dataclass
class ConfirmedSignal:
    """User-confirmed CAN signal definition ready for DBC export."""

    name: str
    channel: int
    can_id: str
    arb_id: int
    is_extended: bool
    dlc: int
    start_bit: int
    length_bits: int
    endian: str  # "intel" or "motorola"
    signed: bool
    scale: float
    offset: float
    unit: str = ""
    min_val: float = 0.0
    max_val: float = 0.0
    confidence: str = "중"
    note: str = ""


def _sanitize_identifier(name: str) -> str:
    cleaned = "".join(ch if (ch.isascii() and (ch.isalnum() or ch == "_")) else "_" for ch in name.strip())
    cleaned = cleaned.strip("_")
    if not cleaned:
        return "Signal_1"
    if cleaned[0].isdigit():
        cleaned = f"Sig_{cleaned}"
    return cleaned[:32]


def generate_dbc_text(signals: list[ConfirmedSignal]) -> str:
    """Build standard Vector DBC text from a list of confirmed signals."""
    lines = [
        'VERSION ""',
        "",
        "NS_ :",
        "\tNS_DESC_",
        "\tCM_",
        "\tBA_DEF_",
        "\tBA_",
        "\tVAL_",
        "\tCAT_DEF_",
        "\tCAT_",
        "\tFILTER",
        "\tBA_DEF_DEF_",
        "\tEV_DATA_",
        "\tENVVAR_DATA_",
        "\tSGTYPE_",
        "\tSGTYPE_VAL_",
        "\tBA_DEF_SGTYPE_",
        "\tBA_SGTYPE_",
        "\tSIG_TYPE_REF_",
        "\tVAL_TABLE_",
        "\tSIG_GROUP_",
        "\tSIG_VALTYPE_",
        "\tSIGTYPE_VALTYPE_",
        "\tBO_TX_BU_",
        "\tBA_DEF_REL_",
        "\tBA_REL_",
        "\tBA_DEF_DEF_REL_",
        "\tBU_SG_REL_",
        "\tBU_EV_REL_",
        "\tBU_BO_REL_",
        "\tSG_MUL_VAL_",
        "",
        "BS_:",
        "",
        "BU_: VehicleECU ReverseEng",
        "",
    ]

    grouped: dict[tuple[int, bool, int], list[ConfirmedSignal]] = defaultdict(list)
    for sig in signals:
        grouped[(sig.arb_id, sig.is_extended, sig.dlc)].append(sig)

    comments: list[str] = []
    for (arb_id, is_ext, dlc), sig_list in sorted(grouped.items(), key=lambda x: x[0][0]):
        dbc_id = (arb_id | 0x80000000) if is_ext else arb_id
        msg_name = f"MSG_{arb_id:X}"
        lines.append(f"BO_ {dbc_id} {msg_name}: {dlc} VehicleECU")
        for sig in sig_list:
            sig_name = _sanitize_identifier(sig.name)
            bo_flag = "1" if sig.endian == "intel" else "0"
            sign_flag = "-" if sig.signed else "+"
            unit_safe = sig.unit.replace('"', "")
            lines.append(
                f' SG_ {sig_name} : {sig.start_bit}|{sig.length_bits}@{bo_flag}{sign_flag} '
                f'({sig.scale:.6g},{sig.offset:.6g}) [{sig.min_val:.4g}|{sig.max_val:.4g}] "{unit_safe}" ReverseEng'
            )
            note_txt = f"Confidence={sig.confidence}; CH={sig.channel}"
            if sig.note:
                note_txt += f"; {sig.note}"
            note_txt = note_txt.replace('"', "'")
            comments.append(f'CM_ SG_ {dbc_id} {sig_name} "{note_txt}";')
        lines.append("")

    if comments:
        lines.extend(comments)
        lines.append("")

    return "\n".join(lines)


def save_dbc_file(signals: list[ConfirmedSignal], out_path: str) -> str:
    """Write DBC text to disk (UTF-8) and return the generated text."""
    text = generate_dbc_text(signals)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return text
