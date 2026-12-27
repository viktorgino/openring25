# SPDX-License-Identifier: MIT
"""Test sw/wireshark/openring25.lua: tshark must show what the reference model put into the records.

Usage: python3 sw/tests/check_dissector.py TSHARK     needs ref_model
"""

from __future__ import annotations

import pathlib
import random
import struct
import subprocess
import sys
import tempfile
from dataclasses import replace

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ref_model"))

from or25_ref import FrameControlStatus, Or25ControlBlock, Or25Frame, PreambleType  # noqa: E402
from or25_ref.capture import PREAMBLE_CODES, CaptureFilter, block_record, capture_record  # noqa: E402
from or25_ref.cdr import FrameLockOutput, FrameLockState  # noqa: E402

SCRIPT = REPO_ROOT / "sw" / "wireshark" / "openring25.lua"
START = 1_800_000_000

Case = tuple[bytes, dict[str, str]]  # a packet, and the text of its fields


def packet(kind: int, parts: int, words: list[int]) -> bytes:
    return struct.pack(f">4B{len(words)}I", 1, kind, parts, 0, *words)


def frame_case(rng: random.Random, selected: CaptureFilter, bd: int, preamble: PreambleType | None,
               line_code_ok: bool = True, parity_ok: bool = True) -> Case:
    payload = rng.randbytes(60)
    split = 4 * bd if bd >= 6 else 0
    frame = Or25Frame(
        preamble=preamble or PreambleType.FRAME, boundary_descriptor=bd, sync_payload=payload[:split],
        async_payload=payload[split:] if split else b"", unsplit_payload=b"" if split else payload,
        control_slice=rng.randbytes(2), status=FrameControlStatus.from_u7(rng.getrandbits(7)),
    )
    sequence = rng.getrandbits(8)
    out = FrameLockOutput(
        frame=frame if line_code_ok else None, preamble_type=preamble, preamble_ok=preamble is not None,
        bmc_ok=line_code_ok, parity_ok=parity_ok, state=FrameLockState.LOCKED, frame_locked=True)
    words = capture_record(out, sequence, selected)
    parts = selected.streaming | selected.packet << 1 | selected.control << 2
    good = line_code_ok
    status = frame.status.to_u7()
    info = f"Frame {sequence}"
    if good:
        info += f", BD {bd}, status 0x{status:02X}"
        info += {None: ", preamble: unknown", PreambleType.BLOCK: ", preamble: block",
                 PreambleType.ALT: ", preamble: alternative"}.get(preamble, "")
        info += "" if parity_ok else " [parity error]"
    else:
        info += " [line code error]"
    streaming, unsplit = good and selected.streaming, good and not split and (selected.streaming or selected.packet)
    return packet(1, parts, words), {
        "or25.kind": "1", "or25.sequence": str(sequence), "or25.words": str(len(words) - 1),
        "or25.line_code_ok": flag(line_code_ok), "or25.parity_ok": flag(parity_ok),
        "or25.preamble": str(PREAMBLE_CODES[preamble]), "or25.bd": str(bd if good else 0),
        "or25.status": f"0x{status if good else 0:08x}",
        "or25.control": frame.control_slice.hex() if good and selected.control else "",
        "or25.streaming": payload[:split].hex() if streaming else "",
        "or25.packet": payload[split:].hex() if good and split and selected.packet else "",
        "or25.unsplit": payload.hex() if unsplit else "",
        "or25.error.line_code": "" if good else "shown", "or25.error.parity": "" if parity_ok or not good else "shown",
        "or25.error.format": "", "_ws.col.info": info, "_ws.col.protocol": "OpenRing25",
    }


def flag(value: bool) -> str:
    return "1" if value else "0"


def block_case(rng: random.Random, target: int, source: int, kind: int, data: bytes, info: str,
               names: tuple[str, str], errors: int = 0, bad_crc: bool = False, **fields: str) -> Case:
    block = Or25ControlBlock(target_addr=target, source_addr=source, msg_type=kind, data=data, ack=0x0102,
                             arbitration=rng.randbytes(4))
    if bad_crc:
        block = replace(block, crc_override=block.crc ^ 1)
    content, sequence = block.pack(), rng.getrandbits(10)
    normal = {key: "" for key in ("fblock", "inst", "fkt", "op", "tel_id", "tel_len", "parameters", "unused")}
    return packet(2, 0, block_record(content, errors, not bad_crc, sequence)), {
        "or25.kind": "2", "or25.block_sequence": str(sequence), "or25.crc_ok": flag(not bad_crc),
        "or25.frame_errors": f"0x{errors:08x}", "or25.arbitration": content[:4].hex(),
        "or25.target": f"0x{target:04x}", "or25.source": f"0x{source:04x}",
        "or25.address": f"0x{target:04x},0x{source:04x}", "or25.type": f"0x{kind:02x}", "or25.data": data.hex(),
        "or25.crc": f"0x{content[26:28].hex()}", "or25.ack": "0x0102", "or25.reserved": content[30:].hex(),
        "or25.error.crc": "shown" if bad_crc else "", "or25.error.frames": "shown" if errors else "",
        "or25.error.format": "", "_ws.col.info": info, "_ws.col.def_src": names[1], "_ws.col.def_dst": names[0],
        **{f"or25.msg.{key}": value for key, value in (normal | fields).items()},
    }


def cases() -> list[Case]:
    rng = random.Random(4)
    all_parts = CaptureFilter(True, True, True)
    found = [
        frame_case(rng, all_parts, bd, preamble)
        for bd in (0, 4, 5, 6, 11, 15)
        for preamble in (PreambleType.BLOCK, PreambleType.FRAME, PreambleType.ALT, None)
    ]
    for number in range(1, 8):
        selected = CaptureFilter(bool(number & 1), bool(number & 2), bool(number & 4))
        found += [frame_case(rng, selected, bd, PreambleType.FRAME) for bd in (4, 9, 15)]
    found += [
        frame_case(rng, all_parts, 9, PreambleType.FRAME, parity_ok=False),
        frame_case(rng, all_parts, 9, PreambleType.FRAME, line_code_ok=False, parity_ok=False),
        # Vectors C and D of specs/control_channel.md section 9
        block_case(
            rng, 0x0101, 0x0100, 0, bytes.fromhex("2200100208102000 0CDEADBEEF 00000000"),
            "FBlock 0x22.0, Fkt 0x100, OP 0x2: 1020000CDEADBEEF",
            ("0x0101 (position 1)", "0x0100 (position 0)"), fblock="0x22", inst="0x00", fkt="0x0100", op="0x0002",
            tel_id="0", tel_len="8", parameters="1020000cdeadbeef", unused="00000000"),
        block_case(
            rng, 0x03C8, 0x0100, 0, bytes.fromhex("0201A00C010100000000000000 00000000"),
            "FBlock 0x02.1, Fkt 0xA00, OP 0xC: 01", ("0x03C8 (blocking broadcast)", "0x0100 (position 0)"),
            fblock="0x02", inst="0x01", fkt="0x0a00", op="0x000c", tel_id="0", tel_len="1", parameters="01",
            unused="00" * 11),
        block_case(
            rng, 0x0322, 0x0402, 0, bytes.fromhex("22FF1234 2C") + bytes(range(12)),
            "FBlock 0x22.255, Fkt 0x123, OP 0x4, middle segment: 000102030405060708090A0B [errors in frames]",
            ("0x0322 (group)", "0x0402 (position 2)"), errors=0x8001, fblock="0x22", inst="0xff", fkt="0x0123",
            op="0x0004", tel_id="2", tel_len="12", parameters=bytes(range(12)).hex()),
        block_case(
            rng, 0x03FF, 0x0180, 0, bytes.fromhex("22011234 5F") + bytes(range(12)),
            "FBlock 0x22.1, Fkt 0x123, OP 0x4, TelID 5: 000102030405060708090A0B [wrong CRC]",
            ("0x03FF (unblocking broadcast)", "0x0180"), bad_crc=True, fblock="0x22", inst="0x01", fkt="0x0123",
            op="0x0004", tel_id="5", tel_len="15", parameters=bytes(range(12)).hex()),
        block_case(
            rng, 0x0100, 0x0101, 3, rng.randbytes(17), "Resource allocate",
            ("0x0100 (position 0)", "0x0101 (position 1)")),
        block_case(
            rng, 0x0000, 0xFFFF, 0x77, bytes(17), "Message type 0x77", ("0x0000", "0xFFFF")),
    ]
    good = found[0][0]
    broken = [b"\1", good[:7], good[:-1], good + b"\0", b"\2" + good[1:], good[:1] + b"\3" + good[2:],
              good[:2] + b"\1" + good[3:], found[-1][0][:-4]]
    unknown = {"or25.error.format": "shown", "_ws.col.info": "Unknown recording", "or25.kind": ""}
    found += [(content, unknown) for content in broken]
    return found


def main() -> None:
    tshark = sys.argv[1]
    wanted = cases()
    file = struct.pack(">IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 256, 147)
    for k, (content, _) in enumerate(wanted):
        file += struct.pack(">IIII", START, k, len(content), len(content)) + content
    names = sorted({name for _, fields in wanted for name in fields})
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / "test.pcap"
        path.write_bytes(file)
        command = [tshark, "-n", "-X", f"lua_script:{SCRIPT}", "-r", str(path), "-T", "fields", "-E", "separator=/t"]
        for name in names:
            command += ["-e", name]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    messages = [line for line in result.stderr.splitlines() if line.strip() and "Running as user" not in line]
    if result.returncode or messages:
        sys.exit("\n".join([f"tshark ended with {result.returncode}:", *messages]))
    lines = result.stdout.splitlines()
    if len(lines) != len(wanted):
        sys.exit(f"{len(lines)} packets instead of {len(wanted)}")
    wrong = 0
    for k, (line, (_, fields)) in enumerate(zip(lines, wanted)):
        shown = dict(zip(names, line.split("\t"), strict=True))
        for name, value in fields.items():
            text = shown[name].replace("True", "1").replace("False", "0") if name.endswith("_ok") else shown[name]
            if name.startswith("or25.error.") and text:
                text = "shown"
            if text != value:
                wrong += 1
                print(f"packet {k + 1}, {name}: {text!r} instead of {value!r}")
    if wrong:
        sys.exit(f"{wrong} fields are wrong")
    print(f"{len(wanted)} packets are shown as they should be")


if __name__ == "__main__":
    main()
