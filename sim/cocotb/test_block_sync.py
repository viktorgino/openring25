# SPDX-License-Identifier: Apache-2.0
"""or25_block_sync against Or25BlockSyncFsm. specs/gateware.md section 4.3.

The checks are in BlockSyncChecker in or25_framing.py.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence

import cocotb
from or25_framing import BLOCK_INPUTS, BLOCK_LIMIT, BLOCK_OUTPUTS, BlockSyncChecker
from or25_sim import run
from or25_stim import PRE_ALT, PRE_BLOCK, PRE_FRAME, PRE_NONE
from or25_tb import BatchBench

from or25_ref import (
    ASSUMED_WIRE_PROFILE,
    BLOCKING_BROADCAST_ADDR,
    CONTROL_BLOCK_FRAMES,
    AckState,
    ControlMsgType,
    ControlWireProfile,
    Crc16Params,
    NodeAddresses,
    Or25ControlBlock,
)

IDLE = (0,) * len(BLOCK_INPUTS)
SHORTEST_FRAME = 512  # cycles
RELOCK = 520  # cycles from a loss of lock to the next frame: a preamble and 1024 UIs at least
GOOD, BAD_PARITY, BAD_CODE = (1, 1), (1, 0), (0, 0)  # frame_bmc_ok, frame_parity_ok

# Seen in the model, summed over all tests of a run. The last test checks that none is missing.
total: Counter[str] = Counter()


class Traffic:
    """Builds the inputs of the module from frames."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.rows: list[tuple[int, ...]] = []

    def frame(self, pre: int, control: bytes, ok: tuple[int, int] = GOOD, extra: int = 0) -> int:
        """Append a frame with these control bytes and noise in the others, as fast as frames
        can come, plus extra cycles. Returns the cycle of frame_end."""
        noise = self.rng.randbytes(64)
        length = SHORTEST_FRAME + extra
        rows = [IDLE] * length
        for number in range(64):
            data = control[number - 61] if number in (61, 62) else noise[number]
            if number == 0:
                data &= 0x0F
            rows[(16 * number + 15) * length // 1024] = (1, number, data, 0, 0, 0, 0, 0)
        number, data = rows[-1][1:3]
        rows[-1] = (1, number, data, 1, 0, pre, *ok)
        self.rows += rows
        return len(self.rows) - 1

    def lose(self, cycle: int) -> None:
        """Lose the lock at a cycle, up to 72 cycles after the last frame, or within it."""
        self.rows += [IDLE] * (cycle + 1 - len(self.rows))
        row = self.rows[cycle]
        self.rows[cycle:] = [(*row[:4], 1, *row[5:])] + [IDLE] * RELOCK

    def block(
        self,
        content: bytes | None = None,
        start: int = PRE_BLOCK,
        errors: dict[int, tuple[int, int]] | None = None,
        frames: int = CONTROL_BLOCK_FRAMES,
    ) -> int:
        """Append the first frames of a block. Returns the cycle of the last frame_end."""
        content = content or self.rng.randbytes(32)
        last = 0
        for k in range(frames):
            last = self.frame(
                PRE_FRAME if k else start, content[2 * k : 2 * k + 2], (errors or {}).get(k, GOOD)
            )
        return last


class SyncBench(BatchBench):
    def __init__(self, dut) -> None:
        super().__init__(dut, BLOCK_INPUTS, BLOCK_OUTPUTS)

    async def play(
        self,
        rows: Sequence[tuple[int, ...]],
        what: str,
        *,
        k_miss: int = 3,
        profile: ControlWireProfile = ASSUMED_WIRE_PROFILE,
    ) -> BlockSyncChecker:
        crc = profile.crc
        await self.reset(
            cfg_k_miss=k_miss, cfg_crc_poly=crc.poly, cfg_crc_init=crc.init,
            cfg_crc_xorout=crc.xorout, cfg_crc_refin=int(crc.refin), cfg_crc_refout=int(crc.refout),
            cfg_crc_first=profile.crc_first_byte, cfg_crc_last=profile.crc_last_byte,
        )
        trace = await self.run(rows)
        checker = BlockSyncChecker(k_miss, profile)
        what = f"{what}, k_miss={k_miss}, {profile}"
        checker.check(rows, trace, what)
        total.update(checker.seen)
        return checker

    async def check(self, traffic: Traffic, what: str, **settings) -> BlockSyncChecker:
        """Reset, play the frames and check all results."""
        return await self.play([*traffic.rows, *[IDLE] * (BLOCK_LIMIT + 2)], what, **settings)


def message(rng: random.Random, profile: ControlWireProfile = ASSUMED_WIRE_PROFILE) -> bytes:
    """A block with random content and the right CRC."""
    return Or25ControlBlock(
        arbitration=rng.randbytes(4), target_addr=rng.getrandbits(16),
        source_addr=rng.getrandbits(16), msg_type=rng.randrange(256), data=rng.randbytes(17),
        ack=rng.getrandbits(16), reserved=rng.randbytes(2), profile=profile,
    ).pack()


def flip_bit(content: bytes, bit: int) -> bytes:
    changed = bytearray(content)
    changed[bit // 8] ^= 0x80 >> bit % 8
    return bytes(changed)


@cocotb.test()
async def registered_outputs(dut) -> None:
    traffic = Traffic(random.Random(0))
    traffic.block()
    await SyncBench(dut).check_registered(
        BLOCK_INPUTS, traffic.rows, cfg_k_miss=1, cfg_crc_poly=0x1021, cfg_crc_init=0xFFFF,
        cfg_crc_xorout=0, cfg_crc_refin=0, cfg_crc_refout=0, cfg_crc_first=0, cfg_crc_last=25,
    )


@cocotb.test()
async def published_layout_vectors(dut) -> None:
    """The vectors of specs/control_channel.md section 9."""
    bench = SyncBench(dut)
    rng = random.Random(1)
    padding = bytes(4)
    vector_c = Or25ControlBlock(
        target_addr=0x0101, source_addr=0x0100, msg_type=ControlMsgType.NORMAL,
        data=bytes.fromhex("22001002081020000CDEADBEEF") + padding,
    )
    received = vector_c.receive_at(NodeAddresses(logical=0x0101))[0]
    vector_d = Or25ControlBlock(
        target_addr=BLOCKING_BROADCAST_ADDR, source_addr=0x0100, msg_type=ControlMsgType.NORMAL,
        data=bytes.fromhex("0201A00C0101") + bytes(11),
        ack=ASSUMED_WIRE_PROFILE.encode_ack(AckState.RECEIVED),
    )
    contents = [
        bytes(26) + bytes.fromhex("304E") + padding,
        bytes.fromhex("00000000010101000022001002081020000CDEADBEEF00000000993600000000"),
        bytes.fromhex("00000000010101000022001002081020000CDEADBEEF00000000993600010000"),
        bytes.fromhex("0000000003C80100000201A00C01010000000000000000000000414700010000"),
    ]
    assert contents[1:] == [vector_c.pack(), received.pack(), vector_d.pack()]
    traffic = Traffic(rng)
    for content in contents:
        traffic.block(content)
    checker = await bench.check(traffic, "vectors")
    assert checker.blocks == [(content, True, 0) for content in contents]

    # Vector A covers only 9 bytes
    traffic = Traffic(rng)
    content = b"123456789" + rng.randbytes(17) + bytes.fromhex("29B1") + padding
    traffic.block(content)
    traffic.block(flip_bit(content, 71))
    checker = await bench.check(traffic, "123456789", profile=ControlWireProfile(crc_last_byte=8))
    assert [crc_ok for _, crc_ok, _ in checker.blocks] == [True, False]


@cocotb.test()
async def crc_settings(dut) -> None:
    """Every parameter of the CRC counts, and so does every single bit of the covered bytes."""
    bench = SyncBench(dut)
    rng = random.Random(2)
    settings = [
        (Crc16Params(refin=True), 0, 25),
        (Crc16Params(refout=True), 0, 25),
        (Crc16Params(xorout=0xFFFF), 0, 25),
        (Crc16Params(poly=0x8005, init=0, refin=True, refout=True), 4, 25),
        (Crc16Params(poly=0xA097, init=0x1D0F, refin=True, refout=True, xorout=0x8001), 0, 0),
        (Crc16Params(init=0), 25, 25),
        (Crc16Params(xorout=0x0102), 13, 13),
        (Crc16Params(), 1, 24),
    ]
    for _ in range(2):
        first = rng.randrange(26)
        params = Crc16Params(
            rng.getrandbits(16) | 1, rng.getrandbits(16), rng.random() < 0.5, rng.random() < 0.5,
            rng.getrandbits(16),
        )
        settings.append((params, first, rng.randrange(first, 26)))
    for params, first, last in settings:
        profile = ControlWireProfile(crc=params, crc_first_byte=first, crc_last_byte=last)
        traffic = Traffic(rng)
        good = message(rng, profile)
        contents = [good, message(rng, profile)]
        contents += [flip_bit(good, bit) for bit in (8 * first, 8 * last + 7, 208, 223)]
        for byte in sorted({max(0, first - 1), min(25, last + 1), 28} - {first, last}):
            contents.append(flip_bit(good, 8 * byte + rng.randrange(8)))
        # The two CRC bytes swapped, and a CRC of zero
        contents += [good[:26] + good[27:25:-1] + good[28:], good[:26] + bytes(2) + good[28:]]
        for content in contents:
            traffic.block(content)
        checker = await bench.check(traffic, "CRC", profile=profile)
        assert [block[0] for block in checker.blocks] == contents
        assert [ok for _, ok, _ in checker.blocks][:6] == [True, True] + [False] * 4


@cocotb.test()
async def frame_errors(dut) -> None:
    """Each frame has its bit in the mask. Bad parity does not touch the bytes, and a preamble
    that was not recognised is not an error of the frame."""
    bench = SyncBench(dut)
    rng = random.Random(3)
    traffic = Traffic(rng)
    masks = []
    for ok in (BAD_PARITY, BAD_CODE):
        for k in range(CONTROL_BLOCK_FRAMES):
            traffic.block(message(rng), errors={k: ok})
            masks.append(1 << k)
    for _ in range(12):
        bad = rng.sample(range(CONTROL_BLOCK_FRAMES), rng.randrange(CONTROL_BLOCK_FRAMES + 1))
        traffic.block(message(rng), errors={k: rng.choice((BAD_PARITY, BAD_CODE)) for k in bad})
        masks.append(sum(1 << k for k in bad))
    checker = await bench.check(traffic, "frame errors")
    assert [mask for _, _, mask in checker.blocks] == masks
    assert [ok for _, ok, _ in checker.blocks][:16] == [True] * 16

    traffic = Traffic(rng)
    traffic.block()
    traffic.block()
    for start in (PRE_NONE, PRE_ALT, PRE_BLOCK):
        for k in range(CONTROL_BLOCK_FRAMES):
            pre = rng.choice((PRE_NONE, PRE_FRAME, PRE_ALT)) if k else start
            traffic.frame(pre, rng.randbytes(2))
    checker = await bench.check(traffic, "unknown preambles")
    assert [mask for _, _, mask in checker.blocks] == [0] * 5


@cocotb.test()
async def missed_starts(dut) -> None:
    """k_miss starts in a row with an unknown preamble end the block lock. Other starts, and a
    new lock, set the count back."""
    bench = SyncBench(dut)
    rng = random.Random(4)
    for k_miss in (1, 3, 15):
        traffic = Traffic(rng)
        traffic.block()
        traffic.block()
        blocks = 2
        for other in (PRE_BLOCK, PRE_ALT) if k_miss < 15 else (PRE_ALT,):
            for start in (other, *[PRE_NONE] * (k_miss - 1), other):
                traffic.block(start=start)
                blocks += 1
        for start in [PRE_NONE] * k_miss:
            traffic.block(start=start)
        blocks += k_miss - 1
        # Lost: the last block did not count. The next lock starts with a count of 0.
        for start in (PRE_BLOCK, PRE_BLOCK, *[PRE_NONE] * (k_miss - 1), PRE_BLOCK):
            traffic.block(start=start)
            blocks += 1
        checker = await bench.check(traffic, "missed starts", k_miss=k_miss)
        assert len(checker.blocks) == blocks

    # The same count when the block lock ends with a block preamble in the wrong place
    for k_miss in (2, 3):
        traffic = Traffic(rng)
        misses = [PRE_NONE] * (k_miss - 1)
        for start in (PRE_BLOCK, PRE_BLOCK, *misses[1:]):
            traffic.block(start=start)
        traffic.block(start=PRE_NONE, frames=5)
        for start in (PRE_BLOCK, PRE_BLOCK, *misses, PRE_BLOCK):
            traffic.block(start=start)
        checker = await bench.check(traffic, "missed starts, wrong place", k_miss=k_miss)
        assert len(checker.blocks) == 2 * k_miss + 2


@cocotb.test()
async def random_preambles(dut) -> None:
    """Every row of the table in specs/control_channel.md section 3, in random order."""
    bench = SyncBench(dut)
    rng = random.Random(5)
    for number in range(4):
        k_miss = (3, 2, 3, 1)[number]
        damage = (0.01, 0.03, 0.03, 0.1)[number]
        traffic = Traffic(rng)
        place = 0
        for _ in range(330):
            pre = PRE_FRAME if place else rng.choice((1, 1, 1, 0, 3))
            if rng.random() < damage:
                pre = rng.randrange(4)
                place = 0 if pre == PRE_BLOCK else place
            ok = rng.choice((*[GOOD] * 20, BAD_PARITY, BAD_CODE))
            end = traffic.frame(pre, rng.randbytes(2), ok, rng.choice((0, 0, 0, 1, 40)))
            place = (place + 1) % CONTROL_BLOCK_FRAMES
            if rng.random() < damage / 4:
                traffic.lose(end + rng.choice((rng.randrange(72), -rng.randrange(1, 500))))
        await bench.check(traffic, f"random preambles {number}", k_miss=k_miss)


@cocotb.test()
async def loss_near_frame_end(dut) -> None:
    """The results of a frame are still delivered when the lock is lost up to 64 cycles later."""
    bench = SyncBench(dut)
    rng = random.Random(6)
    delays = (*range(8), 15, 16, 17, 24, 31, 32, 33, 40, 48, 56, 62, 63, 64, 65, 70)
    traffic = Traffic(rng)
    blocks = 0
    for delay in delays:
        # The last frame completes a block that began before the block lock
        traffic.block()
        traffic.lose(traffic.frame(PRE_BLOCK, rng.randbytes(2)) + delay)
        blocks += 1
    checker = await bench.check(traffic, "loss after a start")
    assert len(checker.blocks) == blocks

    traffic = Traffic(rng)
    for delay in delays[::2]:
        # The last frame completes a block within the block lock
        traffic.block()
        traffic.lose(traffic.block() + delay)
    for frames in (1, 7):
        # The last frame is one in the middle of a block
        for delay in (0, 1, 20, 64):
            traffic.lose(traffic.block(frames=frames) + delay)
    for delay in (0, 1, 30, 64):
        # The last frame gives an error, in both states and at both places
        for blocks_before, frames, pre in ((0, 3, PRE_BLOCK), (0, 16, PRE_FRAME),
                                           (1, 16, PRE_FRAME), (1, 5, PRE_BLOCK)):
            for _ in range(blocks_before):
                traffic.block()
            traffic.block(frames=frames)
            traffic.lose(traffic.frame(pre, rng.randbytes(2)) + delay)
    # Within a frame, also between the control bytes and the end of the frame
    for back in (1, 7, 8, 9, 16, 17, 100, 448):
        traffic.lose(traffic.block(frames=4) - back)
    await bench.check(traffic, "loss after other frames")


@cocotb.test()
async def reset_in_the_middle(dut) -> None:
    """A reset ends everything at once, also results that have not come out yet."""
    bench = SyncBench(dut)
    rng = random.Random(7)
    for delay in (0, 1, 2, 5, 10, 20, 40, 63, 200, 500):
        traffic = Traffic(rng)
        end = traffic.block() + 1 + delay
        end += SHORTEST_FRAME * rng.randrange(2)
        traffic.block(errors={0: BAD_PARITY})
        await bench.reset()
        await bench.run(traffic.rows[:end])
        # Frame 1 of the block that the reset cut off must not count as its continuation
        traffic = Traffic(rng)
        traffic.frame(PRE_FRAME, rng.randbytes(2))
        traffic.block(message(rng))
        traffic.block(message(rng))
        checker = await bench.check(traffic, f"reset {delay} cycles after a frame")
        assert [(ok, mask) for _, ok, mask in checker.blocks] == [(True, 0)] * 2


@cocotb.test()
async def nothing_left_out(dut) -> None:
    """Must run last: the tests above have seen every row of the state table."""
    cases = [("BLOCK_UNLOCKED", "inside")]
    cases += [(s, p) for s in ("BLOCK_SYNCING", "BLOCK_LOCKED") for p in ("start", "inside")]
    wanted = [
        f"{state}, {place}, {pre}"
        for state, place in cases
        for pre in (PRE_NONE, PRE_BLOCK, PRE_FRAME, PRE_ALT)
    ]
    wanted += ["another miss, kept", "another miss, given up"]
    wanted += [f"lost in {s}" for s in ("BLOCK_UNLOCKED", "BLOCK_SYNCING", "BLOCK_LOCKED")]
    wanted += [f"block, crc_ok {ok}" for ok in (True, False, None)]
    missing = [name for name in wanted if not total[name]]
    assert not missing, f"never seen: {missing}"


def test_block_sync() -> None:
    run("or25_block_sync_batch", __file__)
