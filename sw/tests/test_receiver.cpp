// SPDX-License-Identifier: MIT
// The node as a listener, with a gateware that has no transmitter.
#include <algorithm>
#include <array>
#include <catch2/catch_test_macros.hpp>
#include <utility>
#include <vector>

#include "bench.hpp"
#include "openring25/node_table.hpp"

using namespace openring25;
using sim::kMs;

TEST_CASE("a listener follows a ring from the dark to normal operation and back") {
    Bench bench;
    REQUIRE(bench.node.start(listener(Rate::khz_48), bench.board.now_ms()) == Error::none);
    CHECK(bench.node.state() == State::clock);
    CHECK(bench.until(State::searching, 50).rate == Rate::khz_48);

    bench.play(vectors::starting_uis, 48'000);
    bench.until(State::locked, 5);
    bench.wait(10);  // the lock is stable now, but the master says that the ring is open
    CHECK(bench.report.state == State::locked);
    CHECK((bench.report.core.get(CoreStatus::lock_stable) && bench.report.core.get(CoreStatus::bd) == 4));

    bench.play(vectors::running_uis, 48'000);
    bench.until(State::ring_closed, 10);
    CHECK(bench.report.core.get(CoreStatus::bd) == 11);
    bench.board.dark();
    bench.board.run(kMs);
    CHECK(bench.poll().events.get(IrqStatus::lock_lost));
    CHECK(bench.report.state == State::searching);
    CHECK(bench.report.counts.frame_locks_lost == 1);
    CHECK_FALSE(bench.poll().events.get(IrqStatus::lock_lost));  // an event is reported once
    CHECK_FALSE(bench.board.was_lit());
}

TEST_CASE("a listener finds the frame rate") {
    const auto [rate, frequency] = GENERATE(std::pair{Rate::khz_44_1, 44'100.0}, std::pair{Rate::khz_48, 48'000.0});
    Bench bench;
    REQUIRE(bench.node.start(listener(Rate::automatic), bench.board.now_ms()) == Error::none);
    for (int k = 0; k < 120; ++k) {  // it does not search in the dark
        bench.wait(1);
        CHECK(bench.report.rate == Rate::khz_44_1);
    }
    bench.play(vectors::running_uis, frequency * (1 + 200e-6));
    CHECK(bench.until(State::ring_closed, 120).rate == rate);
    bench.board.dark();
    bench.play(vectors::starting_uis, rate == Rate::khz_48 ? 44'100 : 48'000);
    bench.wait(100);  // it keeps the rate that worked
    CHECK((bench.report.rate == rate && bench.report.state == State::searching));
}

TEST_CASE("frame records have the content of the frames") {
    Settings settings = listener(Rate::khz_44_1);
    settings.capture.set(CaptureCtrl::streaming, true).set(CaptureCtrl::packet, true).set(CaptureCtrl::control, true);
    Bench bench;
    REQUIRE(bench.node.start(settings, bench.board.now_ms()) == Error::none);
    bench.play(vectors::running_uis, 44'100);
    bench.until(State::ring_closed, 50);

    std::size_t place = 0, count = 0;  // in the list of frames
    for (int k = 0; k < 6; ++k) {
        bench.board.run(0.777 * kMs);
        const Error error = bench.node.read_frames([&](const FrameRecord& record) {
            const auto fits = [&](const vectors::Frame& frame) {
                return std::equal(record.streaming.begin(), record.streaming.end(), frame.bytes, frame.bytes + 44) &&
                       std::equal(record.packet.begin(), record.packet.end(), frame.bytes + 44, frame.bytes + 60) &&
                       std::equal(record.control.begin(), record.control.end(), frame.bytes + 60, frame.bytes + 62) &&
                       record.status == frame.status && record.bd == frame.bd &&
                       record.preamble == (frame.block ? Preamble::block : Preamble::frame);
            };
            const auto& frames = vectors::running_frames;
            if (count++ == 0) {
                place = static_cast<std::size_t>(std::find_if(std::begin(frames), std::end(frames), fits) - frames);
                REQUIRE(place < std::size(frames));
            }
            REQUIRE(fits(frames[place]));
            CHECK((record.line_code_ok && record.parity_ok && record.lost == 0));
            place = (place + 1) % std::size(frames);
        });
        REQUIRE(error == Error::none);
    }
    CHECK(count > 200);
}

TEST_CASE("control blocks arrive, and tell which nodes send") {
    Settings settings = listener(Rate::khz_44_1);
    settings.control_blocks = true;
    settings.interrupts.set(IrqEnable::conditions, 2);  // control_ready
    Bench bench;
    REQUIRE(bench.node.start(settings, bench.board.now_ms()) == Error::none);
    CHECK_FALSE(bench.board.irq());
    bench.play(vectors::running_uis, 44'100);
    bench.until(State::locked, 50);
    bench.poll();
    bench.board.run(10 * kMs);
    CHECK(bench.board.irq());

    std::array<HeardNode, 8> memory;
    NodeTable table(memory);
    std::size_t count = 0, wrong = 0;
    REQUIRE(bench.node.read_blocks([&](const BlockRecord& block) {
        const auto same = [&](std::size_t first) {
            for (std::size_t k = 0; k < 32; ++k) {
                if (vectors::running_frames[first + k / 2].bytes[60 + k % 2] != block.bytes[k]) return false;
            }
            return true;
        };
        std::size_t first = 0;
        while (first < std::size(vectors::running_frames) && !same(first)) first += 16;
        CHECK(first < std::size(vectors::running_frames));
        CHECK((block.lost == 0 && block.frame_errors == 0 && block.target() == 0x0101 && block.ack() == 1));
        ++count;
        wrong += !block.crc_ok;
        table.add(block, bench.board.now_ms());
    }) == Error::none);
    CHECK(count >= 16);

    std::vector<std::uint16_t> addresses;
    for (const HeardNode& node : table.nodes()) addresses.push_back(node.address);
    std::sort(addresses.begin(), addresses.end());
    CHECK(addresses == std::vector<std::uint16_t>{0x0100, 0x0101, 0x0180, 0x0402});
    CHECK((wrong > 0 && table.counts().wrong_crc == wrong && table.counts().no_source > 0));
    const Counts counts = bench.poll().counts;
    CHECK((counts.blocks >= count && counts.wrong_crc >= wrong && counts.line_code_errors == 0));
    CHECK(bench.poll().counts.blocks <= 1);
}

TEST_CASE("audio from the ring comes out of the pins") {
    Bench bench;
    REQUIRE(bench.node.start(listener(Rate::khz_44_1), bench.board.now_ms()) == Error::none);
    const SlotSet slots{Slot{5, 2}, Slot{40, 4}};
    CHECK(bench.node.set_rx_slots(slots, 9) == Error::bad_argument);
    REQUIRE(bench.node.set_rx_slots(slots, 11) == Error::none);
    bench.play(vectors::running_uis, 44'100);
    bench.until(State::ring_closed, 50);
    bench.wait(30);  // until the clock follows the ring, or a frame may be left out
    bench.board.clear_audio();
    bench.board.run(5 * kMs);

    const auto& audio = bench.board.audio();
    REQUIRE(audio.size() > 200);
    const auto& frames = vectors::running_frames;
    const auto fits = [&](std::size_t frame, const std::array<std::uint32_t, 2>& words) {
        const std::uint8_t* b = frames[frame % std::size(frames)].bytes;
        const auto word = [&](std::size_t first) { return std::uint32_t{b[first - 1]} << 8 | b[first]; };
        return words[0] == word(5) << 16 && words[1] == (word(40) << 16 | word(42));
    };
    std::size_t first = 0;
    while (first < std::size(frames) && !fits(first, audio[0])) ++first;
    REQUIRE(first < std::size(frames));
    std::size_t wrong = 0;
    for (std::size_t k = 0; k < audio.size(); ++k) wrong += !fits(first + k, audio[k]);
    CHECK(wrong == 0);
}

TEST_CASE("nothing is written if the settings or the device are wrong") {
    Bench bench;
    const auto refused = [&](Settings settings) {
        const Error error = bench.node.start(settings, 0);
        CHECK(bench.node.bus().read<ClockCtrl>().value() == Value<ClockCtrl>());
        CHECK(bench.node.state() == State::stopped);
        return error;
    };
    Settings slave{.role = Role::slave, .rate = Rate::khz_48};
    CHECK(refused(slave) == Error::not_permitted);
    slave.permit = TxPermit::only_openring25_nodes;
    CHECK(refused(slave) == Error::no_transmitter);
    slave.rate = Rate::automatic;
    CHECK(refused(slave) == Error::bad_argument);
    CHECK(refused({.rate = Rate::khz_48, .wake = true}) == Error::bad_argument);
    CHECK(refused({.rate = Rate::khz_48, .trim = 60'001}) == Error::bad_argument);
    Settings cdr{.rate = Rate::khz_48};
    cdr.cdr.set(CdrLimits::n_cdr, 5);
    CHECK(refused(cdr) == Error::bad_argument);
    Settings crc{.rate = Rate::khz_48};
    crc.crc_format.set(CrcFormat::last, 26);
    CHECK(refused(crc) == Error::bad_argument);

    CHECK(bench.node.set_rx_slots({}, 11) == Error::wrong_state);
    CHECK(bench.node.set_tx_slots({}, 11, 0) == Error::wrong_state);
    CHECK(bench.node.close_ring(11) == Error::wrong_state);
    CHECK(bench.node.poll(0).value().state == State::stopped);
}

TEST_CASE("a missing clock chip is reported") {
    Bench bench;
    bench.board.chip.present = false;
    bench.board.run(5 * kMs);
    REQUIRE(bench.node.start(listener(Rate::khz_44_1), bench.board.now_ms()) == Error::none);
    Error error = Error::none;
    for (int k = 0; k < 120 && error == Error::none; ++k) {
        bench.board.run(kMs);
        error = bench.node.poll(bench.board.now_ms()).error();
    }
    CHECK(error == Error::clock_fault);
    CHECK(bench.node.state() == State::failed);
    CHECK_FALSE(bench.node.bus().read<CoreCtrl>().value().get(CoreCtrl::run));

    bench.board.chip.present = true;
    REQUIRE(bench.node.start(listener(Rate::khz_44_1), bench.board.now_ms()) == Error::none);
    bench.until(State::searching, 100);
}

TEST_CASE("the node waits for its clock after a loss, but not for ever") {
    Bench bench;
    REQUIRE(bench.node.start(listener(Rate::khz_44_1), bench.board.now_ms()) == Error::none);
    bench.play(vectors::running_uis, 44'100);
    bench.until(State::ring_closed, 50);
    bench.board.chip.lose_registers();
    CHECK(bench.until(State::clock, 5).events.get(IrqStatus::pll_lost));
    Error error = Error::none;
    int polls = 0;
    for (; polls < 150 && error == Error::none; ++polls) {
        bench.board.run(kMs);
        error = bench.node.poll(bench.board.now_ms()).error();
    }
    CHECK(error == Error::timeout);
    CHECK((polls >= 100 && polls <= 103));
}

// ---- Devices that the gateware cannot be ----

namespace {
/// Registers in memory, all of which can be written. After fail_after transfers the bus is dead.
struct FakeDevice final : Transport {
    std::array<std::uint32_t, 256> memory{};
    int fail_after = 10'000, stuck = -1;
    std::uint32_t late_event = 0;  // comes just before the host clears events
    std::vector<std::pair<std::size_t, std::uint32_t>> written;

    FakeDevice() {
        memory[Id::number] = Id::reset;
        memory[Version::number] = Version::reset;
    }
    /// The clock runs, and these bits of CORE_STATUS are 1 too.
    void works(Value<CoreStatus> status = {}) {
        memory[ClockStatus::number] = Value<ClockStatus>().set(ClockStatus::ready, true).word();
        memory[CoreStatus::number] = status.set(CoreStatus::pll_locked, true).word();
    }
    bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) override {
        if (--fail_after < 0) return false;
        const std::size_t step = out[0] & 0x40 ? 0 : 1;
        for (std::size_t k = 0; k < in.size(); ++k) {
            in[k] = static_cast<std::uint8_t>(memory[out[1] + step * (k / 4)] >> (24 - 8 * (k % 4)));
        }
        for (std::size_t k = 2; (out[0] & 0x80) && k < out.size(); k += 4) {
            const std::size_t number = out[1] + step * (k / 4);
            const std::uint32_t word = std::uint32_t{out[k]} << 24 | std::uint32_t{out[k + 1]} << 16 |
                                       std::uint32_t{out[k + 2]} << 8 | out[k + 3];
            written.emplace_back(number, word);
            if (number == IrqStatus::number) {
                memory[number] |= std::exchange(late_event, 0);
                memory[number] &= ~word;  // a 1 clears an event
            } else if (static_cast<int>(number) != stuck) {
                memory[number] = word;
            }
        }
        return true;
    }
};
}  // namespace

TEST_CASE("other devices are refused") {
    FakeDevice device;
    Node node(device);
    device.memory[Id::number] = 0;
    CHECK(node.start({}, 0) == Error::wrong_device);
    device.memory[Id::number] = Id::reset;
    device.memory[Version::number] = 2u << 16;
    CHECK(node.start({}, 0) == Error::wrong_version);
    Settings pattern;
    pattern.role = Role::master;
    pattern.permit = TxPermit::only_openring25_nodes;
    pattern.test_pattern = true;
    device.memory[CoreStatus::number] = 1u << 2;  // tx_allowed
    device.memory[Version::number] = 1u << 16;
    CHECK(node.start(pattern, 0) == Error::wrong_version);
    device.memory[Version::number] = 1u << 16 | 1;
    CHECK(node.start(pattern, 0) == Error::none);
    device.memory[Version::number] = 1u << 16 | 7;
    CHECK(node.start({}, 0) == Error::none);
}

TEST_CASE("a setting that does not stay is noticed") {
    FakeDevice device;
    Node node(device);
    for (const int number : {+LinePreamble::number, +ClockCtrl::number, +SettleFrames::number}) {
        device.stuck = number;
        device.memory[static_cast<std::size_t>(number)] = 0;
        CHECK(node.start({}, 0) == Error::not_accepted);
        CHECK(node.state() == State::stopped);
    }
}

TEST_CASE("events from before the start do not count, and none is lost") {
    FakeDevice device;
    device.memory[IrqStatus::number] = Value<IrqStatus>().set(IrqStatus::clock_fault, true).word();
    Node node(device);
    REQUIRE(node.start({}, 0) == Error::none);
    CHECK(node.poll(1).ok());

    device.works();
    device.memory[IrqStatus::number] = Value<IrqStatus>().set(IrqStatus::lock_gained, true).word();
    device.late_event = Value<IrqStatus>().set(IrqStatus::lock_lost, true).word();
    const Report first = node.poll(2).value(), second = node.poll(3).value(), third = node.poll(4).value();
    CHECK((first.events.get(IrqStatus::lock_gained) && !first.events.get(IrqStatus::lock_lost)));
    CHECK((!second.events.get(IrqStatus::lock_gained) && second.events.get(IrqStatus::lock_lost)));
    CHECK(third.events.word() == 0);
}

TEST_CASE("each frame rate gets its full time") {
    FakeDevice device;
    device.works(Value<CoreStatus>().set(CoreStatus::light, true));
    Node node(device);
    Settings settings;
    settings.rate = Rate::automatic;
    REQUIRE(node.start(settings, 0) == Error::none);
    Rate last = Rate::khz_44_1;
    std::uint32_t changed = 0;
    int changes = 0;
    for (std::uint32_t quarter = 0; quarter < 4 * 220; ++quarter) {  // four times in each ms
        const Report report = node.poll(quarter / 4).value();
        if (report.rate == last) continue;
        CHECK(quarter / 4 - changed > Node::rate_limit_ms);
        CHECK(report.state == State::clock);
        last = report.rate;
        changed = quarter / 4;
        ++changes;
    }
    CHECK(changes == 4);
}

TEST_CASE("the slots to the ring change only while no samples are sent") {
    FakeDevice device;
    const auto status = Value<CoreStatus>().set(CoreStatus::tx_allowed, true);
    device.works(status);
    Node node(device);
    Settings settings;
    settings.role = Role::master;
    settings.permit = TxPermit::only_openring25_nodes;
    REQUIRE(node.start(settings, 0) == Error::none);
    REQUIRE(node.poll(1).ok());
    CHECK(node.close_ring(12) == Error::wrong_state);  // the lock is not stable
    device.works(Value(status).set(CoreStatus::lock_stable, true));
    CHECK(node.close_ring(12) == Error::none);

    const auto audio = [](bool enable) {
        return std::pair<std::size_t, std::uint32_t>(AudioCtrl::number,
                                                     Value<AudioCtrl>().set(AudioCtrl::tx_enable, enable).word());
    };
    std::uint32_t now = 10;
    for (const std::uint8_t first : {5, 9}) {  // from no slots, and from others
        const SlotSet slots{Slot{first, 1}};
        device.written.clear();
        REQUIRE(node.set_tx_slots(slots, 12, now) == Error::none);
        std::vector<std::uint32_t> times(device.written.size(), now);
        while (!node.tx_slots_ready() && times.size() < 10) {
            REQUIRE(node.poll(++now).ok());
            times.resize(device.written.size(), now);
        }
        const decltype(device.written) wanted{
            audio(false), {TxMap::number, first}, {TxMap::number + 1u, 0}, audio(true)};
        REQUIRE(device.written == wanted);
        CHECK((times[1] - times[0] >= 2 && times[3] - times[2] >= 2));
    }
}

TEST_CASE("a record that a loss of the clock cut off does not spoil the next one") {
    FakeDevice device;
    Node node(device);
    Settings settings;
    settings.capture.set(CaptureCtrl::control, true);
    REQUIRE(node.start(settings, 0) == Error::none);
    device.works();
    REQUIRE(node.poll(1).ok());
    device.memory[CaptureData::number] = 1u << 27 | 3u << 25 | 11u << 16;  // one word follows
    device.memory[ControlData::number] = 8u << 27;                         // 8 words follow

    int frames = 0, blocks = 0;
    const auto read = [&](std::uint32_t frame_words, std::uint32_t block_words) {
        device.memory[CaptureLevel::number] = frame_words;
        device.memory[ControlLevel::number] = block_words;
        CHECK(node.read_frames([&](const FrameRecord&) { ++frames; }) == Error::none);
        CHECK(node.read_blocks([&](const BlockRecord&) { ++blocks; }) == Error::none);
    };
    read(1, 4);
    REQUIRE(node.poll(2).ok());  // nothing has happened, so they go on
    read(2, 5 + 4);
    CHECK((frames == 1 && blocks == 1));
    device.memory[IrqStatus::number] = Value<IrqStatus>().set(IrqStatus::pll_lost, true).word();
    REQUIRE(node.poll(3).ok());
    read(1, 8);
    CHECK((frames == 1 && blocks == 1));
    read(1, 1);
    CHECK((frames == 2 && blocks == 2));
}

TEST_CASE("a bus that fails at any time gives an error and no records") {
    for (int working = 0; working < 60; ++working) {
        FakeDevice device;
        device.fail_after = working;
        device.memory[CaptureLevel::number] = 3;  // three damaged frames
        Node node(device);
        Error error = node.start({}, 0);
        if (error == Error::none) error = node.poll(0).error();
        if (error == Error::none) {
            error = node.read_frames([](const FrameRecord&) {});
            CHECK((error == Error::none || error == Error::bus));
        } else {
            CHECK(error == Error::bus);
            CHECK((node.state() == State::stopped || node.state() == State::failed));
        }
    }
}
