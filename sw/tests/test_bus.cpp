// SPDX-License-Identifier: MIT
// Registers and the bus, against the gateware and against a transport that fails.
#include <array>
#include <catch2/catch_test_macros.hpp>
#include <vector>

#include "board.hpp"
#include "openring25/bus.hpp"

using namespace openring25;

namespace {
/// Keeps what was sent. After fail_after transfers all others fail.
struct Recorder final : Transport {
    std::vector<std::vector<std::uint8_t>> sent;
    std::vector<std::size_t> asked;
    std::size_t fail_after = 1000;

    bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) override {
        if (sent.size() == fail_after) return false;
        sent.emplace_back(out.begin(), out.end());
        asked.push_back(in.size());
        for (std::size_t k = 0; k < in.size(); ++k) in[k] = static_cast<std::uint8_t>(k);
        return true;
    }
};

template <class Reg, class F>
concept CanGet = requires(Value<Reg> value, F field) { value.get(field); };
}  // namespace

// A field works with its own register only
static_assert(CanGet<CoreCtrl, decltype(CoreCtrl::run)>);
static_assert(!CanGet<CoreStatus, decltype(CoreCtrl::run)>);
static_assert(CoreCtrl::number == 4 && BlockCount::number == 0x0C8 / 4);
static_assert(Value<LinePreamble>().word() == 0xE4E2E8);
static_assert(Value<CoreCtrl>().get(CoreCtrl::master_bd) == 4);

TEST_CASE("fields are put into a register and taken out again") {
    Value<CoreCtrl> ctrl;
    ctrl.set(CoreCtrl::run, true).set(CoreCtrl::role, NodeRole::slave).set(CoreCtrl::master_bd, 15);
    CHECK(ctrl.word() == 0xF21);
    CHECK(ctrl.get(CoreCtrl::role) == NodeRole::slave);
    CHECK_FALSE(ctrl.get(CoreCtrl::wake));

    for (const std::int32_t trim : {0, 1, -1, 60000, -60000, 65535, -65536}) {
        const auto value = Value<ClockTrim>().set(ClockTrim::trim, trim);
        CHECK(value.word() < 1u << 17);
        CHECK(value.get(ClockTrim::trim) == trim);
    }
}

TEST_CASE("the bytes of the transfers are those of the protocol") {
    Recorder recorder;
    Bus bus(recorder);
    std::array<std::uint32_t, 2> words{};
    REQUIRE(bus.read(0x05, words) == Error::none);
    CHECK(recorder.sent.back() == std::vector<std::uint8_t>{0x00, 0x05, 0, 0});
    CHECK(recorder.asked.back() == 8);
    CHECK(words == std::array<std::uint32_t, 2>{0x00010203, 0x04050607});

    REQUIRE(bus.read_fifo(0x0A, words) == Error::none);
    CHECK(recorder.sent.back() == std::vector<std::uint8_t>{0x40, 0x0A, 0, 0});

    words = {0x11223344, 0xA0B0C0D0};
    REQUIRE(bus.write(0x18, words) == Error::none);
    CHECK(recorder.sent.back() == std::vector<std::uint8_t>{0x80, 0x18, 0x11, 0x22, 0x33, 0x44, 0xA0, 0xB0, 0xC0, 0xD0});
    CHECK(recorder.asked.back() == 0);
}

TEST_CASE("long transfers are divided") {
    Recorder recorder;
    Bus bus(recorder);
    std::vector<std::uint32_t> words(150);
    REQUIRE(bus.read(3, words) == Error::none);
    CHECK(recorder.asked == std::vector<std::size_t>{256, 256, 88});
    CHECK(recorder.sent[2][1] == 3 + 128);
    CHECK(words[64] == 0x00010203);

    recorder.sent.clear();
    REQUIRE(bus.read_fifo(3, words) == Error::none);
    CHECK(recorder.sent[2][1] == 3);

    recorder.sent.clear();
    REQUIRE(bus.write(3, words) == Error::none);
    CHECK(recorder.sent.size() == 3);
    CHECK(recorder.sent[1].size() == 2 + 256);
    CHECK(recorder.sent[2][1] == 3 + 128);
}

TEST_CASE("a failed transfer is reported and is the last one") {
    Recorder recorder;
    recorder.fail_after = 1;
    Bus bus(recorder);
    std::vector<std::uint32_t> words(200);
    CHECK(bus.read(0, words) == Error::bus);
    CHECK(bus.write(0, words) == Error::bus);
    CHECK(recorder.sent.size() == 1);
    const auto result = bus.read<Id>();
    CHECK_FALSE(result.ok());
    CHECK(result.error() == Error::bus);
}

TEST_CASE("the gateware answers with the reset values of regs.h") {
    sim::Board board;
    Bus bus(board);
    std::array<std::uint32_t, 0x94 / 4> words;
    REQUIRE(bus.read(0, words) == Error::none);
    const auto same = [&]<class Reg>(Value<Reg> value) { return words[Reg::number] == value.word(); };
    CHECK(same(Value<Id>()));
    CHECK(same(Value<Version>()));
    CHECK(same(Value<CoreCtrl>()));
    CHECK(same(Value<CaptureCtrl>()));
    CHECK(same(Value<LinePreamble>()));
    CHECK(same(Value<LineFormat>()));
    CHECK(same(Value<CdrLimits>()));
    CHECK(same(Value<LockLimits>()));
    CHECK(same(Value<StableLimit>()));
    CHECK(same(Value<CrcPoly>()));
    CHECK(same(Value<CrcFormat>()));
    CHECK(same(Value<ClockCtrl>()));
    CHECK(same(Value<PhaseLimits>()));
    CHECK(same(Value<SettleFrames>()));

    REQUIRE(bus.write(Value<Scratch>(0xA5)) == Error::none);
    CHECK(bus.read<Scratch>().value().get(Scratch::value) == 0xA5);
}

TEST_CASE("the clock starts and stops with the chip") {
    sim::Board board;
    Bus bus(board);
    board.run(20 * sim::kMs);
    CHECK(bus.read<ClockStatus>().value().get(ClockStatus::ready));
    CHECK(bus.read<CoreStatus>().value().get(CoreStatus::pll_locked));
    CHECK(std::abs(board.chip.frequency() / (512 * 44100.0) - 1) < 1e-6);
    board.chip.lose_registers();
    board.run(10 * sim::kUs);
    CHECK_FALSE(bus.read<CoreStatus>().value().get(CoreStatus::pll_locked));
    CHECK_FALSE(board.was_lit());
}
