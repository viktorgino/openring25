// SPDX-License-Identifier: MIT
// The program for real boards on simulated ones, specs/bring_up.md.
#include <algorithm>
#include <cmath>
#include <deque>
#include <functional>
#include <string>
#include <vector>

#include "bench.hpp"
#include "ring_test.hpp"

using namespace openring25;
using sim::kMs;
using sim::kNs;
using sim::kUs;
using tools::NodeCounts;
using tools::RingTest;
using tools::TestSettings;
using tools::Verdict;

namespace {

/// Changes the words that the program reads from a board: command 0x00 for registers, 0x40 for a FIFO
struct Port final : Transport {
    sim::Board& board;
    std::function<void(int command, int number, std::span<std::uint32_t> words)> change;
    explicit Port(sim::Board& b) : board(b) {}
    bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) override {
        const bool ok = board.transfer(out, in);
        if (!change || in.empty()) return ok;
        std::vector<std::uint32_t> words(in.size() / 4);
        for (std::size_t k = 0; k < in.size(); ++k) words[k / 4] = words[k / 4] << 8 | in[k];
        change(out[0], out[1], words);
        for (std::size_t k = 0; k < in.size(); ++k) in[k] = static_cast<std::uint8_t>(words[k / 4] >> (24 - 8 * (k % 4)));
        return ok;
    }
    /// Changes one register from now on
    void change_register(int wanted, std::function<std::uint32_t(std::uint32_t)> to) {
        change = [=](int command, int number, std::span<std::uint32_t> words) {
            const int place = wanted - number;
            if (command == 0 && place >= 0 && place < int(words.size())) words[std::size_t(place)] = to(words[std::size_t(place)]);
        };
    }
};

/// Boards with one clock, the first one is the master
struct Ring {
    std::deque<sim::Board> boards;
    std::deque<Port> ports;
    std::vector<std::string> told;
    std::optional<RingTest> test;

    explicit Ring(std::size_t count) {
        for (std::size_t k = 0; k < count; ++k) {
            boards.emplace_back().chip.ppm = k % 2 ? -40 : 40;
            ports.emplace_back(boards.back());
        }
    }
    void connect() {
        for (std::size_t k = 0; k < boards.size(); ++k) {
            boards[(k + 1) % boards.size()].listen_to(boards[k], (300 + 200 * static_cast<double>(k)) * kNs);
        }
    }
    [[nodiscard]] double now() const {
        double latest = 0;
        for (const sim::Board& each : boards) latest = std::max(latest, each.now());
        return latest;
    }
    bool begin(TestSettings settings, std::vector<Role> roles) {
        settings.stable.set(StableLimit::n_stable, 64);
        std::vector<tools::TestNode> nodes;
        for (std::size_t k = 0; k < roles.size(); ++k) nodes.push_back({"board" + std::to_string(k), &ports[k], roles[k]});
        test.emplace(std::move(nodes), settings, [this] { return 7'000 + static_cast<std::uint64_t>(now() / kMs); },
                     [this](const std::string& text) { told.push_back(text); });
        return test->start();
    }
    bool step() {
        const double next = now() + kMs;
        for (sim::Board& each : boards) each.run_until(next);
        return test->step();
    }
    void steps(int count) {
        for (int k = 0; k < count; ++k) REQUIRE(step());
    }
    void finish(int limit_ms = 2000) {
        while (step()) REQUIRE(--limit_ms > 0);
    }
    void until_measuring() {
        for (int k = 0; !test->measuring(); ++k) {
            INFO(k);
            REQUIRE((step() && k < 500));
        }
    }
    [[nodiscard]] std::string report() const { return test->report("today"); }
    [[nodiscard]] bool reports(const std::string& text) const { return report().find(text) != std::string::npos; }
};

/// So short that a rate of errors below 1e-4 is enough
TestSettings short_test(std::uint64_t measure_ms = 60) {
    TestSettings settings;
    settings.permit = TxPermit::only_openring25_nodes;
    settings.measure_ms = measure_ms;
    settings.wait_ms = 400;
    settings.ber_limit = 1e-4;
    return settings;
}

}  // namespace

TEST_CASE("the limit of the bit error rate") {
    NodeCounts counts;
    CHECK(counts.ber_below() == 1);
    counts.blocks = 1'000'000;
    CHECK(counts.bits() == 8'064'000'000.0);
    const auto expected = [&] { return counts.ber_below() * counts.bits(); };
    // Exact upper limits of a Poisson distribution, from tables
    CHECK(std::abs(expected() - 3.00) < 0.04);
    counts.line_code_errors = 1;
    CHECK(std::abs(expected() - 4.74) < 0.04);
    counts.parity_errors = 9;
    CHECK(std::abs(expected() - 16.96) < 0.04);
    counts = {};
    counts.blocks = 1;
    counts.parity_errors = 60'000;
    CHECK(counts.ber_below() == 1);
}

TEST_CASE("every kind of error makes the counts unclean") {
    CHECK(NodeCounts{.blocks = 5, .samples = 3, .unknown_preambles = 1, .compared = 2}.clean());
    CHECK_FALSE(NodeCounts{.line_code_errors = 1}.clean());
    CHECK_FALSE(NodeCounts{.parity_errors = 1}.clean());
    CHECK_FALSE(NodeCounts{.frame_locks_lost = 1}.clean());
    CHECK_FALSE(NodeCounts{.block_locks_lost = 1}.clean());
    CHECK_FALSE(NodeCounts{.plls_lost = 1}.clean());
    CHECK_FALSE(NodeCounts{.clock_faults = 1}.clean());
    CHECK_FALSE(NodeCounts{.interruptions = 1}.clean());
    CHECK_FALSE(NodeCounts{.wrong_content = 1}.clean());
}

TEST_CASE("the test pattern is recognised") {
    std::vector<std::uint8_t> bytes{0x00, 0x02, 0x00, 0x0C, 0x00, 0x28};  // begins like the pattern
    CHECK(tools::pattern_errors(bytes) == 0);
    bytes[2] ^= 0x01;
    CHECK(tools::pattern_errors(bytes) == 3);
    bytes[2] ^= 0x01;
    bytes[5] ^= 0x01;
    CHECK(tools::pattern_errors(bytes) == 1);
    // Zeros fit the rule, but the pattern never has so many
    CHECK(tools::pattern_errors(std::vector<std::uint8_t>(2)) == 1);
    CHECK(tools::pattern_errors(std::vector<std::uint8_t>(60)) == 465);
}

TEST_CASE("a loop without errors passes") {
    Ring ring(1);
    ring.connect();
    REQUIRE(ring.begin(short_test(250), {Role::master}));
    ring.until_measuring();
    CHECK(ring.test->progress().starts_with("0:00:00 measured; board0: 0 damaged frames"));
    ring.finish();
    INFO(ring.report());
    CHECK(ring.test->verdict() == Verdict::passed);
    CHECK(ring.test->reasons().empty());
    const NodeCounts& counts = ring.test->counts(0);
    CHECK(std::abs(static_cast<double>(counts.blocks) - 250 * 3) < 6);
    // Three times about 48 frames, all of them in full
    CHECK((counts.samples > 120 && counts.samples < 200));
    CHECK(counts.compared == counts.samples);
    CHECK(ring.reports("**Result: passed**"));
    CHECK(ring.reports("| Gateware | 1.1, can send |"));
    CHECK(ring.reports("| Begin | today |"));

    // It is dark afterwards
    ring.boards[0].run(kMs);
    Bus bus(ring.boards[0]);
    CHECK(bus.read<CoreCtrl>().value().word() == Value<CoreCtrl>().word());
    CHECK_FALSE(ring.step());
}

TEST_CASE("damaged light is counted, and the test has failed") {
    Ring ring(1);
    ring.connect();
    REQUIRE(ring.begin(short_test(), {Role::master}));
    ring.until_measuring();
    ring.steps(5);
    ring.boards[0].disturb(20 * kNs);  // one UI
    ring.steps(5);
    CHECK(ring.test->counts(0).damaged_frames() + ring.test->counts(0).unknown_preambles == 1);
    ring.finish();
    CHECK(ring.test->verdict() == Verdict::failed);
    CHECK(ring.test->counts(0).interruptions == 0);
    CHECK(ring.reports("- board0: errors, see the table"));
    CHECK(ring.reports("| Frames with line code errors | 1 |"));
    CHECK(std::any_of(ring.told.begin(), ring.told.end(),
                      [](const std::string& text) { return text.ends_with("board0: line code errors: 1"); }));
}

TEST_CASE("an unplugged fibre is an interruption, and the measurement goes on") {
    Ring ring(1);
    ring.connect();
    REQUIRE(ring.begin(short_test(100), {Role::master}));
    ring.until_measuring();
    ring.steps(5);
    ring.boards[0].dark();
    ring.steps(10);
    const std::uint64_t blocks = ring.test->counts(0).blocks;
    ring.steps(10);
    CHECK(ring.test->counts(0).blocks == blocks);
    ring.connect();
    ring.finish();
    const NodeCounts& counts = ring.test->counts(0);
    INFO(ring.report());
    CHECK((counts.interruptions == 1 && counts.frame_locks_lost >= 1 && counts.blocks > blocks + 100));
    CHECK(ring.test->verdict() == Verdict::failed);
    CHECK(ring.reports("not ready: no light arrives"));
    CHECK(ring.reports("ready again"));
}

TEST_CASE("without errors a short test is too short") {
    Ring ring(1);
    ring.connect();
    TestSettings settings = short_test();
    settings.ber_limit = 1e-9;
    REQUIRE(ring.begin(settings, {Role::master}));
    ring.until_measuring();
    ring.steps(10);
    ring.test->stop();
    CHECK(ring.test->verdict() == Verdict::too_short);
    CHECK((ring.test->measured_ms() >= 10 && ring.test->measured_ms() <= 12));
    CHECK(ring.reports("**Result: too short**"));
    CHECK(ring.reports("not enough bits to show a bit error rate below 1.0e-09"));
    CHECK_FALSE(ring.step());
}

TEST_CASE("a master and a slave make a ring") {
    Ring ring(2);
    ring.connect();
    TestSettings settings = short_test(120);
    settings.audio = true;
    ring.boards[0].set_microphone(true);
    REQUIRE(ring.begin(settings, {Role::master, Role::slave}));
    ring.until_measuring();
    for (sim::Board& each : ring.boards) each.clear_audio();
    ring.finish();
    INFO(ring.report());
    CHECK(ring.test->verdict() == Verdict::passed);
    for (std::size_t k = 0; k < 2; ++k) {
        CHECK(ring.test->counts(k).blocks > 350);
        CHECK(ring.test->counts(k).compared > 60);
    }
    // The master speaks, and its light goes through the slave
    const auto all = [](const sim::Board& board, std::uint32_t word) {
        const auto& heard = board.audio();
        return heard.size() > 1000 && std::all_of(heard.begin(), heard.end(), [&](const auto& pair) {
                   return pair[0] == word && pair[1] == word;
               });
    };
    CHECK(all(ring.boards[1], 0xFFFF'FFFF));
    CHECK(all(ring.boards[0], 0));  // the slave is silent
}

TEST_CASE("the report shows into which node a damaged link leads") {
    Ring ring(2);
    ring.connect();
    REQUIRE(ring.begin(short_test(), {Role::master, Role::slave}));
    ring.until_measuring();
    for (int k = 0; k < 4; ++k) {
        ring.steps(2);
        ring.boards[1].disturb(20 * kNs);
        ring.steps(2);
    }
    ring.finish();
    INFO(ring.report());
    const NodeCounts &slave = ring.test->counts(0), &master = ring.test->counts(1);  // the master comes last
    CHECK((slave.line_code_errors >= 3 && slave.parity_errors == 0));
    CHECK((master.line_code_errors == 0 && master.parity_errors == slave.line_code_errors));
    CHECK(ring.test->reasons().size() == 2);
}

TEST_CASE("the measurement begins after 100 ms without errors") {
    Ring ring(1);
    ring.connect();
    TestSettings settings = short_test();
    settings.wait_ms = 250;
    REQUIRE(ring.begin(settings, {Role::master}));
    ring.steps(90);
    CHECK_FALSE(ring.test->measuring());
    ring.boards[0].disturb(20 * kNs);
    SECTION("once") {
        ring.steps(95);
        CHECK_FALSE(ring.test->measuring());
        ring.steps(10);
        CHECK(ring.test->measuring());
        ring.finish();
        CHECK(ring.test->verdict() == Verdict::passed);
    }
    SECTION("again and again") {
        while (ring.step()) {
            REQUIRE_FALSE(ring.test->measuring());
            if (static_cast<int>(ring.now() / kMs) % 50 == 0) ring.boards[0].disturb(20 * kNs);
        }
        CHECK(ring.reports("- the errors at the start do not end"));
    }
}

TEST_CASE("the ring is closed only when the slave sends frames with a settled clock") {
    const unsigned bit = GENERATE(18u, 19u);  // forwarding, settled
    Ring ring(2);
    ring.connect();
    ring.ports[1].change_register(CoreStatus::number, [=](std::uint32_t word) { return word & ~(1u << bit); });
    TestSettings settings = short_test();
    settings.wait_ms = 150;
    REQUIRE(ring.begin(settings, {Role::master, Role::slave}));
    ring.finish();
    CHECK(ring.reports("- board1: frames arrive, but its clock has not settled"));
    CHECK(ring.reports("- board0: frames arrive, but the ring is not closed (boundary descriptor 4)"));
}

TEST_CASE("a slave with its master on another computer is ready only with a settled clock") {
    const unsigned bit = GENERATE(18u, 19u);  // forwarding, settled
    Ring ring(1);
    ring.boards[0].play(vectors::running_uis, 48'000);
    ring.ports[0].change_register(CoreStatus::number, [=](std::uint32_t word) { return word & ~(1u << bit); });
    TestSettings settings = short_test();
    settings.wait_ms = 150;
    REQUIRE(ring.begin(settings, {Role::slave}));
    ring.finish();
    CHECK(ring.reports("- board0: frames arrive, but its clock has not settled"));
    CHECK(ring.reports("- the ring did not start in time"));
}

TEST_CASE("events and block locks are counted") {
    Ring ring(1);
    ring.connect();
    REQUIRE(ring.begin(short_test(), {Role::master}));
    ring.until_measuring();
    const auto once = [&](int number, std::function<std::uint32_t(std::uint32_t)> change, bool stays) {
        ring.ports[0].change_register(number, std::move(change));
        ring.steps(1);
        if (!stays) ring.ports[0].change = nullptr;
        ring.steps(1);
    };
    once(IrqStatus::number, [](std::uint32_t word) { return word | 1u << 3; }, false);
    CHECK(ring.test->counts(0).plls_lost == 1);
    once(IrqStatus::number, [](std::uint32_t word) { return word | 1u << 6; }, false);
    CHECK((ring.test->counts(0).clock_faults == 1 && ring.test->counts(0).plls_lost == 1));
    once(LockCount::number, [](std::uint32_t word) { return word + (2u << 16); }, true);
    CHECK((ring.test->counts(0).block_locks_lost == 2 && ring.test->counts(0).frame_locks_lost == 0));
    ring.finish();
    CHECK(ring.reports("losses of the PLL lock: 1"));
    CHECK(ring.reports("faults of the clock chip: 1"));
    CHECK(ring.reports("losses of block lock: 2"));
    CHECK(ring.test->verdict() == Verdict::failed);
}

TEST_CASE("recorded frames are checked") {
    // All records have a header and 15 words here
    const auto [place, bits, reason] = GENERATE(table<std::size_t, std::uint32_t, std::string>({
        {0, 3u << 22, "- board0: frames with an unknown preamble"},
        {15, 1u, "- board0: errors, see the table"},
        {1, 1u << 31, "- board0: errors, see the table"},
    }));
    Ring ring(1);
    ring.connect();
    std::size_t count = 0;
    ring.ports[0].change = [&, place = place, bits = bits](int command, int, std::span<std::uint32_t> words) {
        if (command != 0x40) return;
        for (std::uint32_t& word : words) {
            if (count++ % 16 == place) word = place == 0 ? word & ~bits : word ^ bits;
        }
    };
    REQUIRE(ring.begin(short_test(), {Role::master}));
    ring.finish();
    CHECK(ring.test->verdict() == Verdict::failed);
    CHECK(ring.reports(reason));
    const NodeCounts& counts = ring.test->counts(0);
    CHECK((counts.samples > 40 && counts.damaged_frames() == 0));
    CHECK(counts.unknown_preambles == (place == 0 ? counts.samples : 0));
    CHECK(counts.wrong_content == (place == 0 ? 0 : counts.samples));
}

TEST_CASE("a listener measures a ring of other devices") {
    Ring ring(1);
    ring.boards[0].play(vectors::running_uis, 44'100);
    TestSettings settings = short_test();
    settings.permit = TxPermit::none;
    settings.rate = Rate::automatic;
    REQUIRE(ring.begin(settings, {Role::listener}));
    ring.finish();
    INFO(ring.report());
    CHECK(ring.test->verdict() == Verdict::passed);
    CHECK((ring.test->counts(0).samples > 0 && ring.test->counts(0).compared == 0));
    CHECK_FALSE(ring.boards[0].was_lit());
    CHECK(ring.reports("| Frame rate in kHz | 44.1 |"));
}

TEST_CASE("content that is not the test pattern is an error in a ring of one's own") {
    Ring ring(1);
    ring.boards[0].play(vectors::running_uis, 48'000);  // from somewhere else, with another descriptor
    REQUIRE(ring.begin(short_test(), {Role::slave}));
    ring.finish();
    CHECK(ring.test->verdict() == Verdict::failed);
    CHECK(ring.reports("board0: the content of the frames was never recorded"));
}

TEST_CASE("the report says why a ring does not start") {
    Ring ring(2);
    TestSettings settings = short_test();
    settings.wait_ms = 150;
    SECTION("the fibre from the slave is missing") {
        ring.boards[1].listen_to(ring.boards[0], 300 * kNs);
        REQUIRE(ring.begin(settings, {Role::master, Role::slave}));
        ring.finish();
        CHECK(ring.reports("- board0: no light arrives"));
        CHECK(ring.reports("- board1: frames arrive, but the ring is not closed (boundary descriptor 4)"));
    }
    SECTION("the light has no frames") {
        const std::vector<std::uint64_t> stripes(16, 0x3333'3333'3333'3333);
        ring.boards[0].play(stripes, 48'000);
        REQUIRE(ring.begin(settings, {Role::slave}));
        ring.finish();
        CHECK(ring.reports("- board0: light arrives, but no frames are found"));
    }
    CHECK(ring.test->verdict() == Verdict::failed);
    CHECK(ring.reports("- the ring did not start in time"));
}

TEST_CASE("a board check sends no light") {
    Ring ring(2);
    ring.connect();
    TestSettings settings = short_test();
    settings.permit = TxPermit::none;
    settings.check_only = true;
    SECTION("all is well") {
        REQUIRE(ring.begin(settings, {Role::master, Role::slave}));
        ring.finish(100);
        CHECK(ring.test->verdict() == Verdict::passed);
        CHECK(ring.reports("| Test | Port and clock only |"));
    }
    SECTION("the clock chip is missing") {
        ring.boards[1].chip.lose_registers();
        ring.boards[1].chip.present = false;
        const bool started = ring.begin(settings, {Role::listener, Role::listener});
        REQUIRE(started);
        ring.finish(200);
        CHECK(ring.test->verdict() == Verdict::failed);
        CHECK(ring.reports("- board1: the clock"));
    }
    for (const sim::Board& each : ring.boards) CHECK_FALSE(each.was_lit());
}

TEST_CASE("without a permit nothing is started") {
    Ring ring(1);
    TestSettings settings = short_test();
    settings.permit = TxPermit::none;
    CHECK_FALSE(ring.begin(settings, {Role::master}));
    CHECK(ring.test->verdict() == Verdict::failed);
    CHECK(ring.reports("- board0: there is no permit to send"));
    CHECK_FALSE(ring.step());
    CHECK_FALSE(ring.boards[0].was_lit());
}

namespace {
/// Passes everything on, and changes what is read
struct BadPort final : Transport {
    sim::Board& board;
    int good;  // transfers until then
    std::uint8_t change;
    BadPort(sim::Board& b, int g, std::uint8_t c) : board(b), good(g), change(c) {}
    bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) override {
        const bool ok = board.transfer(out, in);
        if (good-- <= 0 && !in.empty()) in.back() ^= change;
        return ok;
    }
};
}  // namespace

TEST_CASE("an SPI port with errors is noticed before anything is started") {
    sim::Board board;
    const auto run = [&](Transport& port) {
        RingTest test({{"port", &port, Role::master}}, short_test(), [&] { return std::uint64_t(board.now() / kMs); });
        CHECK_FALSE(test.start());
        CHECK(test.verdict() == Verdict::failed);
        return test.reasons().at(0);
    };
    BadPort late(board, 300, 0x01);
    CHECK(run(late) == "port: the SPI port makes errors. Try a lower speed.");
    struct Nothing final : Transport {
        bool transfer(std::span<const std::uint8_t>, std::span<std::uint8_t> in) override {
            std::fill(in.begin(), in.end(), std::uint8_t{0xFF});
            return true;
        }
    } nothing;
    CHECK(run(nothing) == "port: no OpenRing25 board answers, ID reads as 0xFFFFFFFF");
    CHECK_FALSE(board.was_lit());
}

TEST_CASE("the list of events has an end") {
    Ring ring(1);
    ring.connect();
    REQUIRE(ring.begin(short_test(300), {Role::master}));
    ring.until_measuring();
    for (int k = 0; k < 230; ++k) {
        ring.boards[0].disturb(20 * kNs);
        ring.steps(1);
    }
    ring.finish();
    CHECK(ring.test->events().size() == RingTest::event_limit);
    CHECK(ring.told.size() == RingTest::event_limit);
    CHECK(ring.reports(" more\n"));
}
