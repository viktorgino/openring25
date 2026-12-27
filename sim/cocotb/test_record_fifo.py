# SPDX-License-Identifier: Apache-2.0
"""or25_record_fifo with both kinds of memory. specs/gateware.md section 5.5.

There is no reference model. check() derives from the inputs alone which words must come out, and
which records may be dropped: only those that needed more than the usable places.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from itertools import accumulate

import cocotb
from cocotb.triggers import Timer
from or25_channels import FIFO_GAP, RESET, Played, Player
from or25_sim import run

INPUTS = {
    "rst": 1, "wr_valid": 1, "wr_data": 32, "wr_commit": 1, "wr_header": 32, "wr_abort": 1, "rd_ready": 1,
}
OUTPUTS = {"dropped": 1, "rd_valid": 1, "level": 16, "rd_data": 32}
UNUSABLE = 4  # places that need not be usable
LEVEL_AGE = 8
READABLE = 16  # cycles from wr_commit to rd_valid
READ_GAP = 4  # cycles in which one word must come


@dataclass(frozen=True)
class Record:
    body: list[tuple[int, int]]  # cycle, word
    commit: int
    header: int


@dataclass
class Seen:
    kept: int = 0
    dropped: int = 0
    places: list[int] = field(default_factory=list)  # n + 1 of each kept record


class Traffic:
    """Write side: records one after the other. Read side: rd_ready for every cycle."""

    def __init__(self, dut, rng: random.Random, addr_bits: int, start: int = RESET) -> None:
        self.player = Player(dut, INPUTS, OUTPUTS)
        self.rng = rng
        self.usable = (1 << addr_bits) - UNUSABLE
        self.cycle = start + 1
        self.start = start
        self.events: list[tuple[int, dict[str, int]]] = []
        self.records: list[Record] = []
        self.gap: Callable[[], int] = lambda: FIFO_GAP
        self.ready: list[int] = [0] * start

    def _event(self, **signals: int) -> int:
        cycle = self.cycle
        self.events.append((cycle, signals))
        self.cycle += self.gap()
        return cycle

    def words(self, count: int) -> list[tuple[int, int]]:
        body = []
        for _ in range(count):
            word = self.rng.getrandbits(32)
            body.append((self._event(wr_valid=1, wr_data=word), word))
        return body

    def record(self, count: int) -> Record:
        body = self.words(count)
        header = self.rng.getrandbits(32)
        self.records.append(Record(body, self._event(wr_commit=1, wr_header=header), header))
        return self.records[-1]

    def aborted(self, count: int) -> None:
        self.words(count)
        self._event(wr_abort=1)

    def read(self, chance: float, until: int | None = None) -> None:
        """rd_ready with this chance in each cycle from the last call on until now."""
        length = (self.cycle if until is None else until) - len(self.ready)
        if length > 0:
            weights = (1 - chance, chance)
            self.ready += self.rng.choices((0, 1), weights, k=length) if 0 < chance < 1 else [int(chance)] * length

    def read_rest(self) -> None:
        """Take everything that can still be in the memory."""
        places = min(self.usable + 2 * UNUSABLE, sum(len(r.body) + 1 for r in self.records))
        self.cycle += READABLE + 2
        self.read(1, self.cycle + READ_GAP * places + 20)

    async def play(self) -> Played:
        stimulus = self.player.stimulus(len(self.ready))
        stimulus.column("rd_ready", self.ready)
        for cycle, signals in self.events:
            if cycle < stimulus.length:
                stimulus.pulse(cycle, **signals)
        stimulus.noise(self.rng, "wr_data", "wr_header")
        played = await self.player.play(stimulus)
        played.check_idle("dropped", "rd_valid", "level")
        return played

    async def check(self, drained: bool = True) -> Seen:
        return check(await self.play(), self.ready, self.records, self.usable, self.start, drained)


def check(
    played: Played, ready: Sequence[int], records: Sequence[Record], usable: int, start: int, drained: bool = True
) -> Seen:
    length = len(ready)
    valid = played.column("rd_valid")
    takes = [k for k in range(start, length) if ready[k] and valid[k - 1]]
    taken = [played.value("rd_data", k - 1) for k in takes]

    # A word that waits stays the same
    for k in range(start, length):
        if valid[k - 1] and not ready[k]:
            assert valid[k], f"rd_valid falls after cycle {k} although the word was not taken"
            before, after = played.value("rd_data", k - 1), played.value("rd_data", k)
            assert before == after, f"rd_data changes from {before:08x} to {after:08x} after cycle {k}"

    takes_before = [0] * (length + 1)
    for k in takes:
        takes_before[k + 1] = 1
    takes_before = list(accumulate(takes_before))  # takes in the cycles before k

    seen = Seen()
    pulses = played.cycles("dropped")
    committed = [0] * (length + 1)  # words that the commit of cycle k makes readable
    expected: list[int] = []
    since: list[int] = []  # cycle of the commit, for each expected word
    for record in records:
        mine = [c for c in pulses if record.commit <= c < record.commit + FIFO_GAP]
        pulses = [c for c in pulses if c not in mine]
        assert len(mine) <= 1, f"{len(mine)} pulses for the record of cycle {record.commit}"
        if mine:
            # Some word or the header came when the usable places did not suffice for it
            arrivals = [*(cycle for cycle, _ in record.body), record.commit]
            most = max(
                len(expected) - takes_before[max(0, cycle - LEVEL_AGE)] + min(n + 1, len(arrivals))
                for n, cycle in enumerate(arrivals, 1)
            )
            assert most > usable, f"record of cycle {record.commit} dropped, but it needs only {most} places"
            seen.dropped += 1
            continue
        words = [record.header, *(word for _, word in record.body)]
        expected += words
        since += [record.commit] * len(words)
        committed[record.commit] = len(words)
        seen.kept += 1
        seen.places.append(len(words))
    assert not pulses, f"dropped pulses without a wr_commit: {pulses}"

    assert len(taken) <= len(expected), f"{len(taken) - len(expected)} words more than were written"
    if taken != expected[: len(taken)]:
        bad = next(n for n, (a, b) in enumerate(zip(taken, expected)) if a != b)
        raise AssertionError(f"word {bad}: got {taken[bad]:08x} in cycle {takes[bad]}, expected {expected[bad]:08x}")
    if drained:
        assert len(taken) == len(expected), f"{len(expected) - len(taken)} words never came"
    early = [n for n, cycle in enumerate(takes) if cycle <= since[n]]
    assert not early, f"word {early[0]} was read before its record was complete"

    # level, and the time until words can be read
    readable = list(accumulate(committed))
    level = played.column("level")
    waiting = 0
    last_take = start
    for k in range(start, length):
        takes_now = takes_before[k + 1]
        low = readable[max(0, k - LEVEL_AGE)] - takes_now
        high = readable[k] - takes_before[max(0, k - LEVEL_AGE) + 1]
        assert low <= level[k] <= high, f"level {level[k]} after cycle {k}, expected {low} to {high}"
        took = takes_now != takes_before[k]
        if took:
            last_take = k
        # Words that have been complete for long enough to be taken in this cycle
        there = k > READABLE and readable[k - READABLE - 1] - takes_before[k] > 0
        waiting = 0 if took or not ready[k] or not there else waiting + 1
        assert waiting < READ_GAP, f"no word in the {READ_GAP} cycles up to {k}"
        if k - last_take > READABLE and k >= READABLE and readable[k - READABLE] - takes_now > 0:
            assert valid[k], f"no word to read after cycle {k}"
    return seen


@cocotb.test()
async def small_random_traffic(dut) -> None:
    """Records of all lengths, aborts, and readers of all speeds, so that some records are dropped."""
    rng = random.Random(1)
    for chance in (0.02, 0.1, 0.15, 0.5, 1):
        traffic = Traffic(dut, rng, 4)
        traffic.gap = lambda: rng.choice((FIFO_GAP, FIFO_GAP, rng.randint(FIFO_GAP, 30)))
        for _ in range(150):
            count = rng.choice((0, 1, 2, rng.randint(0, 6), rng.randint(6, 18)))
            if rng.random() < 0.2:
                traffic.aborted(count)
            else:
                traffic.record(count)
            # Sometimes the reader stops or hurries
            traffic.read(rng.choice((chance, chance, chance, 0, 1)))
        traffic.read_rest()
        seen = await traffic.check()
        assert seen.kept > 30 and seen.dropped > 5, seen
        assert max(seen.places) >= traffic.usable and min(seen.places) == 1, seen.places


@cocotb.test()
async def small_usable_places(dut) -> None:
    """All usable places can be filled, by one record or by several, from each place in the memory."""
    rng = random.Random(2)
    depth = 1 << 4
    for lengths in ([12], [6, 6], [1] * 12, [5, 1, 4, 2], [13], [16], [17], [25], [12, 1], [11, 2, 1], [8, 5, 3]):
        traffic = Traffic(dut, rng, 4)
        fits = []
        for shift in range(depth + 1):
            traffic.read(0)
            total = 0
            for places in lengths:
                traffic.record(places - 1)
                total += places
                fits.append(total <= traffic.usable)
            traffic.read(0)
            # Nothing is left before the next round, which starts one place further on
            for rest in range(2):
                traffic.cycle += READABLE + READ_GAP * (depth + UNUSABLE)
                traffic.read(1)
                if not rest and (sum(lengths) - 1) % depth:
                    traffic.record(shift % 3)
                traffic.read(1)
        traffic.read_rest()
        seen = await traffic.check()
        if all(fits):
            assert not seen.dropped, f"records of {lengths} places do not fit"
        if max(lengths) > 2 * depth - traffic.usable:
            assert seen.dropped, f"a record of {max(lengths)} places in a memory of {depth}"


@cocotb.test()
async def small_full_at_each_point(dut) -> None:
    """The memory gets full at each word of a record or at its header. Then the reader frees it."""
    rng = random.Random(3)
    traffic = Traffic(dut, rng, 4)
    for filled in range(1, 14):
        for count in (0, 1, 3, 13 - filled, 14 - filled, 18):
            if count < 0:
                continue
            traffic.read(1)
            traffic.record(filled - 1)
            if rng.random() < 0.3:
                traffic.aborted(18 - filled)
            traffic.record(count)
            traffic.record(rng.randint(0, 1))  # this one starts afresh
            traffic.read(0)
            traffic.cycle += READABLE + READ_GAP * 20
    traffic.read_rest()
    seen = await traffic.check()
    assert seen.kept > 100 and seen.dropped > 10, seen


@cocotb.test()
async def small_abort(dut) -> None:
    """An abort after each number of words, also of a record that did not fit, leaves no trace."""
    rng = random.Random(4)
    traffic = Traffic(dut, rng, 4)
    for count in range(24):
        traffic.record(rng.randint(0, 2))
        traffic.aborted(count)
        traffic.aborted(0)
        traffic.record(rng.randint(0, 3))
        traffic.read(1 if count % 3 else 0)
        traffic.cycle += 60
        traffic.read(1)
    traffic.read_rest()
    assert (await traffic.check()).dropped == 0


@cocotb.test()
async def small_reset(dut) -> None:
    """A reset at any time empties the memory and forgets the current record."""
    rng = random.Random(5)
    for cut in (3, 10, 40, 47, 90, 130, 170):
        old = Traffic(dut, rng, 4)
        for count in (0, 3, 2, 9, 5):
            old.record(count)
        old.read(0.1, cut)
        start = cut + RESET
        new = Traffic(dut, rng, 4, start)
        new.events = [(cycle, signals) for cycle, signals in old.events if cycle < cut]
        new.ready = old.ready + [1] * RESET
        new.record(11)
        new.record(0)
        new.read(0)
        new.read_rest()
        stimulus = new.player.stimulus(len(new.ready))
        stimulus.hold(cut, rst=1)
        stimulus.hold(start, rst=0)
        stimulus.column("rd_ready", new.ready)
        for cycle, signals in new.events:
            stimulus.pulse(cycle, **signals)
        played = await new.player.play(stimulus)
        played.check_idle("dropped", "rd_valid", "level", first=cut, last=start)
        seen = check(played, new.ready, new.records, new.usable, start)
        assert seen.kept == 2


@cocotb.test()
async def block_ram_traffic(dut) -> None:
    """Records of the length that the block recorder and the capture write, in 256 places."""
    rng = random.Random(6)
    for chance in (0.03, 0.08):
        traffic = Traffic(dut, rng, 8)
        for burst in range(8):
            for _ in range(rng.randint(10, 25)):
                traffic.record(rng.choice((8, 16, 16, 15, 0, 1)))
            traffic.read(chance if burst % 4 else 0)
        traffic.cycle += READ_GAP * 270
        traffic.read(1)
        traffic.record(252)
        traffic.record(1)
        traffic.read_rest()
        seen = await traffic.check()
        assert seen.dropped > 5 and seen.kept > 40, seen


@cocotb.test()
async def spram_filled_twice(dut) -> None:
    """Fill the large memory to the last usable place, empty it, and do it again across its end."""
    rng = random.Random(7)
    traffic = Traffic(dut, rng, 14)
    for _ in range(2):
        places = traffic.usable
        while places:
            count = min(places, rng.choice((17, 17, 17, 400, 1, 9)))
            traffic.record(count - 1)
            places -= count
        traffic.record(16)  # may be dropped
        traffic.record(16)
        traffic.record(16)  # must be: more places than the memory has
        traffic.read(0)
        traffic.cycle += READABLE + READ_GAP * (traffic.usable + 60)
        traffic.read(1)
    traffic.read_rest()
    seen = await traffic.check()
    assert seen.dropped >= 2 and seen.kept >= len(traffic.records) - 6, seen


@cocotb.test()
async def spram_read_and_write_together(dut) -> None:
    """The memory has one port only. Writes come in every eighth cycle while the reader goes on."""
    rng = random.Random(8)
    traffic = Traffic(dut, rng, 14)
    for chance in (1, 0.9, 0.5, 0.2, 0):
        for _ in range(60):
            if rng.random() < 0.1:
                traffic.aborted(rng.randint(0, 16))
            traffic.record(rng.randint(0, 17))
        traffic.read(chance)
    # A large store of words, taken at full speed while new ones come in
    for _ in range(40):
        traffic.record(16)
    traffic.read(1)
    traffic.read_rest()
    assert (await traffic.check()).dropped == 0


@cocotb.test()
async def model_of_the_spram(dut) -> None:
    """The stand-in for the SPRAM cell: 4 write enables, registered output that holds its value."""
    ram = dut
    rng = random.Random(9)
    ram.STANDBY.value = ram.SLEEP.value = ram.CLOCK.value = 0
    ram.POWEROFF.value = 1
    content = {address: 0 for address in (0, 1, 8191, 8192, 16383)}
    output: int | None = None

    async def clock(address: int, data: int, mask: int, write: int, select: int) -> None:
        for name, value in (("ADDRESS", address), ("DATAIN", data), ("MASKWREN", mask), ("WREN", write), ("CHIPSELECT", select)):
            getattr(ram, name).value = value
        await Timer(5, "ns")
        assert output is None or int(ram.DATAOUT.value) == output, "the output changed without a clock edge"
        ram.CLOCK.value = 1
        await Timer(5, "ns")
        ram.CLOCK.value = 0

    for address in content:
        await clock(address, 0, 15, 1, 1)
    for _ in range(400):
        address, data, mask = rng.choice(list(content)), rng.getrandbits(16), rng.randrange(16)
        write, select = rng.getrandbits(1), rng.getrandbits(1)
        await clock(address, data, mask, write, select)
        if select and write:
            keep = sum(15 << 4 * n for n in range(4) if not mask >> n & 1)
            content[address] = (content[address] & keep) | (data & ~keep)
            output = None
        elif select:
            output = content[address]
        if output is not None:
            assert int(ram.DATAOUT.value) == output


def test_small() -> None:
    run("or25_record_fifo_bench", __file__, prefix="small_")


def test_block_ram() -> None:
    run("or25_record_fifo_8_bench", __file__, prefix="block_ram_")


def test_spram() -> None:
    run("or25_record_fifo_spram_bench", __file__, prefix="spram_")


def test_model_of_the_spram() -> None:
    run("or25_spram_bench", __file__, prefix="model_")
