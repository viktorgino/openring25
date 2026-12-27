// SPDX-License-Identifier: MIT
// Starts the nodes of a ring and counts errors, specs/bring_up.md.
#pragma once

#include <cstdint>
#include <deque>
#include <functional>
#include <optional>
#include <span>
#include <string>
#include <vector>

#include "openring25/node.hpp"

namespace openring25::tools {

struct TestNode {
    std::string name;
    Transport* transport = nullptr;
    Role role = Role::listener;
};

struct TestSettings {
    Rate rate = Rate::khz_48;  // automatic only if all nodes are listeners
    TxPermit permit = TxPermit::none;
    bool check_only = false;  // the port and the clock
    bool audio = false;
    std::uint32_t wait_ms = 10'000;
    std::uint64_t measure_ms = 600'000;
    double ber_limit = 1e-9;
    Value<StableLimit> stable{};
};

/// What one node has counted during the measurement
struct NodeCounts {
    std::uint64_t blocks = 0;
    std::uint64_t line_code_errors = 0, parity_errors = 0;  // frames
    std::uint64_t frame_locks_lost = 0, block_locks_lost = 0;
    std::uint64_t plls_lost = 0, clock_faults = 0, interruptions = 0;
    std::uint64_t samples = 0;          // frames of which the content was recorded
    std::uint64_t unknown_preambles = 0;  // in the samples, as the next two
    std::uint64_t compared = 0, wrong_content = 0;

    [[nodiscard]] double bits() const;
    [[nodiscard]] std::uint64_t damaged_frames() const { return line_code_errors + parity_errors; }
    /// The bit error rate is below this with a confidence of 95 %. Without bits: 1.
    [[nodiscard]] double ber_below() const;
    /// No errors. An unknown preamble is none on a ring of other devices, so it does not count here.
    [[nodiscard]] bool clean() const;
};

enum class Verdict : std::uint8_t { passed, too_short, failed };

/// How many bits do not fit the 15 bits before them, specs/gateware.md section 8.2. Zeros would always
/// fit, but the pattern never has 15 of them.
unsigned pattern_errors(std::span<const std::uint8_t> bytes);

class RingTest {
public:
    static constexpr std::size_t event_limit = 200;
    static constexpr std::uint32_t settle_ms = 100, sample_ms = 100;

    struct Event {
        std::uint64_t ms;  // since the start
        std::string text;
    };

    /// clock: milliseconds from any start, must never go back
    /// tell: gets each event, and what the test does
    RingTest(std::vector<TestNode> nodes, const TestSettings& settings, std::function<std::uint64_t()> clock,
             std::function<void(const std::string&)> tell = {});

    /// Checks the ports and starts the nodes. Returns false if the test is over.
    bool start();
    /// Call it every millisecond until it returns false.
    bool step();
    /// Ends the test early. What was measured until now counts.
    void stop();

    [[nodiscard]] bool measuring() const { return phase_ == Phase::measuring; }
    [[nodiscard]] Verdict verdict() const;
    [[nodiscard]] const std::vector<std::string>& reasons() const { return reasons_; }  // why it failed
    [[nodiscard]] std::size_t size() const { return members_.size(); }
    [[nodiscard]] const NodeCounts& counts(std::size_t node) const {  // the master is the last one
        return members_[node].counts;
    }
    [[nodiscard]] const std::vector<Event>& events() const { return events_; }
    [[nodiscard]] std::uint64_t measured_ms() const { return measured_; }
    /// One line about the measurement so far
    [[nodiscard]] std::string progress() const;
    /// Markdown. date: when the test began.
    [[nodiscard]] std::string report(const std::string& date) const;

private:
    enum class Phase : std::uint8_t { idle, closing, settling, measuring, done };
    struct Member {
        TestNode info;
        Node node;
        Report last{};
        NodeCounts counts{};
        std::string gateware{};  // empty: not checked yet
        bool ready = false;
        bool sampling = false;
        explicit Member(TestNode from) : info(std::move(from)), node(*info.transport) {}
    };

    [[nodiscard]] bool has(Role role) const;
    /// The preambles and the content are known
    [[nodiscard]] bool own_ring(const Member& member) const;
    [[nodiscard]] Settings settings_for(const Member& member) const;
    [[nodiscard]] bool is_ready(const Member& member) const;
    [[nodiscard]] std::string missing(const Member& member) const;
    bool check_port(Member& member);
    bool poll(Member& member);
    bool sample();
    void compare(Member& member, const FrameRecord& record);
    bool close_ring();
    bool start_audio();
    bool fail(const std::string& reason);
    void enter(Phase phase);
    void finish();
    void event(const std::string& text);

    std::deque<Member> members_;  // a node cannot be moved
    TestSettings settings_;
    std::function<std::uint64_t()> clock_;
    std::function<void(const std::string&)> tell_;
    Phase phase_ = Phase::idle;
    std::uint64_t begin_ = 0, since_ = 0, now_ = 0;  // begin of the test and of the phase, time of the step
    std::uint64_t measured_ = 0, next_sample_ = 0;
    std::uint64_t more_events_ = 0;
    bool closed_ = false;
    std::vector<std::string> reasons_;
    std::vector<Event> events_;
};

}  // namespace openring25::tools
