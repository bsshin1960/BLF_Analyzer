# CAN network bundle (v1.0)

An open, vendor-neutral JSON document describing one or more CAN networks, so
that a database held in a proprietary or in-house tool can be turned into a
standards-compliant `.dbc` without this server needing any knowledge of that
tool.

The split is deliberate:

- **Your exporter** owns everything proprietary — reading the vendor database,
  resolving its internal keys, applying your naming rules — and emits a bundle.
- **`build_dbc_from_network_json`** owns everything standard — identifier
  legality, bit-layout validation, Vector attribute conventions, DBC emission.

Nothing site-specific belongs in a bundle: it is plain CAN.

## Tools

| Tool | Purpose |
|---|---|
| `inspect_network_bundle(bundle_path)` | Summarize networks, bit rates, counts and cycle times. Writes nothing. |
| `build_dbc_from_network_json(bundle_path, output_path, network=None, allow_duplicate_ids=False, dry_run=False)` | Emit `.dbc` file(s). |

A DBC describes a single bus, so **one network becomes one DBC**:

- one network in the bundle, or `network` named → `output_path` is the file;
- several networks and no `network` → `output_path` is a **directory**, and
  `<NetworkName>.dbc` is written for each.

## Shape

```jsonc
{
  "format": "can-network-bundle",      // required, exactly this
  "version": "1.0",                    // required
  "source": "MyExporter 2.1",          // optional, free text, for traceability
  "generated_at": "2026-11-14T09:00:00Z",   // optional
  "networks": [
    {
      "name": "DCAN",                  // required; becomes the DBC file name
      "baudrate": 1000000,             // bit/s -> BS_ + BA_ "Baudrate"
      "fd_baudrate": null,             // optional CAN FD data phase bit rate
      "bus_type": "CAN",               // "CAN" | "CAN FD"; inferred if omitted
      "comment": "Diagnostic CAN",     // -> BA_ "NetworkComment"
      "nodes": [
        { "name": "VIC" },
        { "name": "Logger" }
      ],
      "messages": [
        {
          "name": "NetworkIdentification",
          "id": 419420449,             // raw arbitration ID, integer
          "is_extended": true,         // 29-bit; inferred when id > 0x7FF
          "dlc": 8,
          "cycle_time_ms": 1000,       // -> BA_ "GenMsgCycleTime"
          "send_type": "Cyclic",       // -> BA_ "GenMsgSendType"
          "is_fd": false,
          "senders": ["VIC"],
          "comment": "…",
          "signals": [
            {
              "name": "Bus_ID",
              "start_bit": 0,          // required
              "length": 8,             // required, bits
              "byte_order": "little_endian",   // or "big_endian"/"intel"/"motorola"
              "is_signed": false,
              "is_float": false,
              "factor": 1.0,
              "offset": 0.0,
              "minimum": null,
              "maximum": null,
              "unit": "",
              "receivers": ["Logger"],
              "comment": "…",
              "value_table": { "0": "Off", "1": "On" }
            }
          ]
        }
      ]
    }
  ]
}
```

Only `format`, `version`, `networks[].name`, `messages[].name`, `messages[].id`,
`signals[].name`, `signals[].start_bit` and `signals[].length` are required.

### Bit numbering

`start_bit` follows the DBC convention:

- **little_endian (Intel)** — `start_bit` is the **least** significant bit.
  A 16-bit signal at `start_bit: 16` occupies bytes 2–3.
- **big_endian (Motorola)** — `start_bit` is the **most** significant bit in
  DBC sawtooth numbering. A 16-bit signal over bytes 0–1 starts at `7`.

Mixing both in one message is allowed; overlaps are detected either way.

## What the generator guarantees

- **Legal identifiers.** DBC names must be C identifiers, so `MCAN1 (MUX5-B)`
  becomes `MCAN1_MUX5_B_`. Runs of substituted characters collapse to a single
  underscore. Every rename is reported in `renamed`, never applied silently.
- **Unique names.** Colliding message or signal names get a `_2` suffix, also
  reported.
- **No overlapping signals** and nothing past the end of the frame — both are
  hard errors carrying an ASCII bit-grid of the conflict.
- **Identifier range** checked against 11-bit or 29-bit as declared.
- **Duplicate arbitration IDs** are rejected, because CANalyzer decodes only
  the first. Pass `allow_duplicate_ids=true` to emit anyway, with a warning.
- **Read-back verification.** The generated text is parsed again before it is
  committed; a message or signal count that changed is a hard failure.
- **Atomic writes** with a `.bak` of any prior file.

## Mapping to DBC

| Bundle field | DBC output |
|---|---|
| `networks[].name` | file name; `BA_ "NetworkComment"` holds `comment` |
| `baudrate` | `BS_:` section and `BA_ "Baudrate"` (plus `BA_ "BusSpeed"`) |
| `bus_type` | `BA_ "BusType"` |
| `nodes[].name` | `BU_:` |
| `messages[].id` + `is_extended` | `BO_` id, with bit 31 set for 29-bit, and `BA_ "VFrameFormat"` |
| `dlc`, `senders`, `comment` | `BO_` length and transmitter, `CM_ BO_` |
| `cycle_time_ms` | `BA_ "GenMsgCycleTime" BO_` |
| `send_type` | `BA_ "GenMsgSendType" BO_` (enum index) |
| signal layout/scaling/unit | `SG_ … start|len@order±  (factor,offset) [min|max] "unit" receivers` |
| `value_table` | `VAL_` |

`send_type` must be one of `Cyclic`, `Event`, `CyclicAndEvent`, `NotUsed`,
`OnChange`, `OnRequest`, `IfActive`; anything else is skipped with a warning.

## Example

```python
build_dbc_from_network_json("vehicle.json", "out/")          # one DBC per network
build_dbc_from_network_json("vehicle.json", "DCAN.dbc", network="DCAN")
inspect_network_bundle("vehicle.json")                        # look before writing
```
