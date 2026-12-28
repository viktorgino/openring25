// SPDX-License-Identifier: MIT
// The roles that send, with a gateware that was built with the transmitter.
#include <algorithm>
#include <catch2/catch_test_macros.hpp>

#include "bench.hpp"

using namespace openring25;
using sim::kMs;
using sim::kNs;

namespace {
Settings sender(Role role) {
    Settings settings = listener(Rate::khz_48);
    settings.role = role;
    settings.permit = TxPermit::only_openring25_nodes;
    settings.capture.set(CaptureCtrl::streaming, true);
    return settings;
}
}  // namespace

TEST_CASE("nothing is sent without a permit, nor by a listener") {
    Bench bench;
    bench.play(vectors::running_uis, 48'000);
    Settings settings = sender(Role::master);
    settings.permit = TxPermit::none;
    CHECK(bench.node.start(settings, bench.board.now_ms()) == Error::not_permitted);
    bench.board.run(10 * kMs);
    settings = sender(Role::listener);
    REQUIRE(bench.node.start(settings, bench.board.now_ms()) == Error::none);
    bench.until(State::ring_closed, 50);
    bench.wait(5);
    CHECK_FALSE(bench.board.was_lit());
    CHECK(bench.node.close_ring(11) == Error::wrong_state);
}

TEST_CASE("a master closes its ring and puts audio into the frames") {
    Bench bench;
    REQUIRE(bench.node.start(sender(Role::master), bench.board.now_ms()) == Error::none);
    bench.board.close_ring(700 * kNs);
    bench.until(State::locked, 50);
    CHECK(bench.report.core.get(CoreStatus::tx_mode) == TxMode::frames);
    CHECK(bench.node.close_ring(5) == Error::bad_argument);
    CHECK(bench.node.close_ring(16) == Error::bad_argument);
    while (!bench.report.core.get(CoreStatus::lock_stable)) bench.wait(1);
    CHECK((bench.report.state == State::locked && bench.report.core.get(CoreStatus::bd) == 4));
    REQUIRE(bench.node.close_ring(12) == Error::none);
    bench.until(State::ring_closed, 5);
    CHECK(bench.report.core.get(CoreStatus::bd) == 12);

    // The microphone gives ones only
    bench.board.set_microphone(true);
    const auto places = [](const FrameRecord& record) {
        CHECK(record.streaming.size() == 48);
        ByteSet ones;
        for (std::size_t k = 0; k < record.streaming.size(); ++k) {
            CHECK((record.streaming[k] == 0 || record.streaming[k] == 0xFF));
            if (record.streaming[k]) ones.set(k + 1);
        }
        return ones;
    };
    const auto bytes_with_ones = [&] {  // in the last frame that came
        ByteSet ones;
        REQUIRE(bench.node.read_frames([&](const FrameRecord& record) {
            if (record.bd == 12) ones = places(record);
        }) == Error::none);
        return ones;
    };
    bench.wait(5);
    CHECK(bytes_with_ones().none());

    const SlotSet first{Slot{3, 2}, Slot{45, 4}};
    CHECK(bench.node.set_tx_slots({Slot{3, 2}, Slot{4, 1}}, 12, bench.board.now_ms()) == Error::bad_argument);
    REQUIRE(bench.node.set_tx_slots(first, 12, bench.board.now_ms()) == Error::none);
    CHECK_FALSE(bench.node.tx_slots_ready());
    bench.wait(10);
    CHECK(bench.node.tx_slots_ready());
    CHECK(bytes_with_ones() == bytes_of(first));

    // All new places are used from the same frame on. The old ones keep what they had, because it goes
    // round the ring.
    const SlotSet second{Slot{20, 4}, Slot{1, 1}};
    const ByteSet before = bytes_of(first), after = before | bytes_of(second);
    REQUIRE(bench.node.set_tx_slots(second, 12, bench.board.now_ms()) == Error::none);
    bool changed = false;
    for (int k = 0; k < 12; ++k) {
        bench.wait(1);
        REQUIRE(bench.node.read_frames([&](const FrameRecord& record) {
            const ByteSet ones = places(record);
            changed = changed || ones == after;
            CHECK(ones == (changed ? after : before));
        }) == Error::none);
    }
    CHECK(changed);
    bench.board.set_microphone(false);
    bench.wait(3);
    (void)bytes_with_ones();
    bench.wait(1);
    CHECK(bytes_with_ones() == before);

    REQUIRE(bench.node.stop() == Error::none);
    bench.board.run(kMs);
    CHECK_FALSE(bench.node.bus().read<CoreStatus>().value().get(CoreStatus::frame_locked));
}

TEST_CASE("only a master with new gateware sends the test pattern") {
    Bench bench;
    bench.board.close_ring(700 * kNs);
    Settings settings = sender(Role::slave);
    settings.test_pattern = true;
    CHECK(bench.node.start(settings, bench.board.now_ms()) == Error::bad_argument);
    settings.role = Role::master;
    REQUIRE(bench.node.start(settings, bench.board.now_ms()) == Error::none);
    bench.until(State::locked, 50);
    CHECK(bench.node.bus().read<CoreCtrl>().value().get(CoreCtrl::test_pattern));
    bench.wait(2);
    std::size_t frames = 0;
    REQUIRE(bench.node.read_frames([&](const FrameRecord& record) {
        frames += std::any_of(record.unsplit.begin(), record.unsplit.end(), [](std::uint8_t byte) { return byte != 0; });
    }) == Error::none);
    CHECK(frames > 40);
    settings.test_pattern = false;
    REQUIRE(bench.node.start(settings, bench.board.now_ms()) == Error::none);
    CHECK_FALSE(bench.node.bus().read<CoreCtrl>().value().get(CoreCtrl::test_pattern));
}

TEST_CASE("a slave follows the ring and passes its frames on") {
    Bench bench;
    Settings settings = sender(Role::slave);
    REQUIRE(bench.node.start(settings, bench.board.now_ms()) == Error::none);
    bench.until(State::searching, 50);
    CHECK_FALSE(bench.board.was_lit());
    bench.play(vectors::running_uis, 48'000 * (1 + 300e-6));
    bench.until(State::ring_closed, 10);
    CHECK(bench.report.core.get(CoreStatus::tx_mode) == TxMode::bypass);
    for (int k = 0; k < 60 && !bench.report.core.get(CoreStatus::forwarding); ++k) bench.wait(1);
    CHECK(bench.report.core.get(CoreStatus::tx_mode) == TxMode::frames);
    CHECK(bench.report.clock.get(ClockStatus::state) >= ClockState::fast);
    CHECK(std::abs(bench.board.chip.frequency() / (512 * 48'000 * (1 + 300e-6)) - 1) < 5e-6);
}

TEST_CASE("a slave can wake a dark ring") {
    Bench bench;
    Settings settings = sender(Role::slave);
    settings.wake = true;
    REQUIRE(bench.node.start(settings, bench.board.now_ms()) == Error::none);
    bench.until(State::searching, 50);
    bench.wait(2);
    CHECK(bench.report.core.get(CoreStatus::tx_mode) == TxMode::frames);
    CHECK(bench.board.was_lit());
}
