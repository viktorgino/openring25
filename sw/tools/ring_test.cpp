// SPDX-License-Identifier: MIT
#include "ring_test.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <utility>

#include "names.hpp"

namespace openring25::tools {

namespace {

constexpr unsigned kBd = 15;             // all bytes are streaming bytes
constexpr double kBlockBits = 16 * 504;  // the preambles are not counted
constexpr std::size_t kPayload = 60;
// Two channels of 4 bytes each, from the master and from the first slave
constexpr SlotSet kFromMaster{Slot{1, 4}, Slot{5, 4}}, kFromSlave{Slot{9, 4}, Slot{13, 4}};
constexpr std::size_t kAudioBytes = 16;

std::string text(const char* format, ...) {
    std::array<char, 256> buffer{};
    va_list values;
    va_start(values, format);
    std::vsnprintf(buffer.data(), buffer.size(), format, values);
    va_end(values);
    return buffer.data();
}

std::string number(std::uint64_t value) { return std::to_string(value); }

/// h:mm:ss, or h:mm:ss.mmm
std::string time_text(std::uint64_t ms, bool exact) {
    const auto seconds = static_cast<unsigned long long>(ms / 1000);
    std::string result = text("%llu:%02llu:%02llu", seconds / 3600, seconds / 60 % 60, seconds % 60);
    return exact ? result + text(".%03u", static_cast<unsigned>(ms % 1000)) : result;
}

}  // namespace

// ---- Counts ----

double NodeCounts::bits() const { return kBlockBits * static_cast<double>(blocks); }

double NodeCounts::ber_below() const {
    if (blocks == 0) return 1;
    const double m = static_cast<double>(damaged_frames()) + 1;
    return std::min(1.0, m * std::pow(1 - 1 / (9 * m) + 1.645 / (3 * std::sqrt(m)), 3) / bits());
}

bool NodeCounts::clean() const {
    return !(line_code_errors || parity_errors || frame_locks_lost || block_locks_lost || plls_lost ||
             clock_faults || interruptions || wrong_content);
}

unsigned pattern_errors(std::span<const std::uint8_t> bytes) {
    unsigned errors = 0, bits = 0;  // the last bits, the newest in bit 0
    for (std::size_t n = 0; n < 8 * bytes.size(); ++n) {
        const unsigned bit = bytes[n / 8] >> (7 - n % 8) & 1;
        if (n >= 15) errors += (bits & 0x7FFF) == 0 || bit != ((bits >> 13 ^ bits >> 14) & 1);
        bits = bits << 1 | bit;
    }
    return errors;
}

// ---- Steps of the test ----

RingTest::RingTest(std::vector<TestNode> nodes, const TestSettings& settings, std::function<std::uint64_t()> clock,
                   std::function<void(const std::string&)> tell)
    : settings_(settings), clock_(std::move(clock)), tell_(std::move(tell)) {
    // The master comes last, so that all others are there when its light comes
    std::stable_partition(nodes.begin(), nodes.end(), [](const TestNode& each) { return each.role != Role::master; });
    for (TestNode& each : nodes) members_.emplace_back(std::move(each));
}

bool RingTest::has(Role role) const {
    return std::any_of(members_.begin(), members_.end(), [&](const Member& each) { return each.info.role == role; });
}

bool RingTest::own_ring(const Member& member) const {
    return member.info.role != Role::listener || has(Role::master);
}

Settings RingTest::settings_for(const Member& member) const {
    Settings settings;
    settings.rate = settings_.rate;
    settings.stable = settings_.stable;
    if (settings_.check_only) return settings;  // a listener
    settings.role = member.info.role;
    settings.permit = settings_.permit;
    settings.test_pattern = member.info.role == Role::master;
    settings.capture.set(CaptureCtrl::streaming, true);
    return settings;
}

bool RingTest::start() {
    begin_ = now_ = clock_();
    for (Member& member : members_) {
        if (!check_port(member)) return false;
    }
    for (Member& member : members_) {
        now_ = clock_();
        Error error = member.node.start(settings_for(member), static_cast<std::uint32_t>(now_));
        // The records come later, and only from time to time
        if (error == Error::none) error = member.node.bus().write(Value<CaptureCtrl>());
        if (error != Error::none) return fail(member.info.name + ": " + explain(error));
    }
    enter(Phase::closing);
    return true;
}

bool RingTest::check_port(Member& member) {
    static_assert(Version::number == Id::number + 1 && Scratch::number == Id::number + 2);
    Bus& bus = member.node.bus();
    std::uint32_t version = 0;
    for (std::uint32_t value = 0; value < 256; ++value) {
        const std::uint32_t sent = 255 - value;  // ends with the reset value
        std::array<std::uint32_t, 3> got{};
        Error error = bus.write(Value<Scratch>(sent));
        if (error == Error::none) error = bus.read(Id::number, got);
        if (error != Error::none) return fail(member.info.name + ": " + explain(error));
        if (value == 0) version = got[1];
        if (got[0] != Id::reset && value == 0) {
            return fail(member.info.name + text(": no OpenRing25 board answers, ID reads as 0x%08X", unsigned{got[0]}));
        }
        if (got[0] != Id::reset || got[1] != version || got[2] != sent) {
            return fail(member.info.name + ": the SPI port makes errors. Try a lower speed.");
        }
    }
    const auto status = bus.read<CoreStatus>();
    if (!status.ok()) return fail(member.info.name + ": " + explain(status.error()));
    const Value<Version> gateware(version);
    member.gateware = text("%u.%u, %s", static_cast<unsigned>(gateware.get(Version::major_version)),
                           static_cast<unsigned>(gateware.get(Version::minor_version)),
                           status.value().get(CoreStatus::tx_allowed) ? "can send" : "cannot send");
    return true;
}

bool RingTest::step() {
    if (phase_ == Phase::idle || phase_ == Phase::done) return false;
    now_ = clock_();
    bool all_ready = true, clean = true;
    for (Member& member : members_) {
        if (!poll(member)) return false;
        all_ready = all_ready && member.ready;
        clean = clean && member.counts.clean();
    }
    if (phase_ == Phase::measuring) {
        measured_ = now_ - since_;
        if (measured_ >= settings_.measure_ms) {
            finish();
            return false;
        }
        return sample();
    }

    if (now_ - begin_ > settings_.wait_ms) {
        for (const Member& member : members_) {
            if (!member.ready) reasons_.push_back(member.info.name + ": " + missing(member));
        }
        return fail(all_ready ? "the errors at the start do not end" : "the ring did not start in time");
    }
    if (phase_ == Phase::closing) {
        if (!close_ring()) return false;
        if (!all_ready) return true;
        if (settings_.check_only) {
            finish();
            return false;
        }
        if (settings_.audio && !start_audio()) return false;
        enter(Phase::settling);
        return true;
    }
    const bool audio_ready = std::all_of(members_.begin(), members_.end(),
                                         [](const Member& each) { return each.node.tx_slots_ready(); });
    if (!all_ready || !clean || !audio_ready) {
        since_ = now_;
        for (Member& member : members_) member.counts = {};
    } else if (now_ - since_ >= settle_ms) {
        enter(Phase::measuring);
        next_sample_ = now_;
        for (Member& member : members_) member.counts = {};
    }
    return true;
}

void RingTest::stop() {
    if (phase_ == Phase::measuring) {
        event("stopped by the user");
        finish();
    } else if (phase_ != Phase::done) {
        (void)fail("stopped before the measurement began");
    }
}

void RingTest::enter(Phase phase) {
    phase_ = phase;
    since_ = now_;
    if (phase == Phase::measuring) event("the measurement begins");
}

bool RingTest::fail(const std::string& reason) {
    reasons_.push_back(reason);
    event(reason);
    finish();
    return false;
}

void RingTest::finish() {
    const bool measured = phase_ == Phase::measuring;
    phase_ = Phase::done;
    for (Member& member : members_) {
        if (!member.gateware.empty()) (void)member.node.stop();
        if (!measured) continue;
        if (!member.counts.clean()) reasons_.push_back(member.info.name + ": errors, see the table");
        if (own_ring(member) && member.counts.unknown_preambles) {
            reasons_.push_back(member.info.name + ": frames with an unknown preamble");
        }
        if (own_ring(member) && !member.counts.compared && member.counts.ber_below() < settings_.ber_limit) {
            reasons_.push_back(member.info.name + ": the content of the frames was never recorded");
        }
    }
}

// ---- One node ----

bool RingTest::is_ready(const Member& member) const {
    const Report& last = member.last;
    if (settings_.check_only) return last.state != State::clock;
    return last.state == State::ring_closed &&
           (member.info.role != Role::slave ||
            (last.core.get(CoreStatus::forwarding) && last.core.get(CoreStatus::settled)));
}

std::string RingTest::missing(const Member& member) const {
    const Value<CoreStatus> core = member.last.core;
    if (member.last.state == State::clock) return "its clock does not run";
    if (!core.get(CoreStatus::light)) return "no light arrives";
    if (!core.get(CoreStatus::frame_locked)) return "light arrives, but no frames are found";
    if (member.info.role == Role::slave &&
        !(core.get(CoreStatus::forwarding) && core.get(CoreStatus::settled))) {
        return "frames arrive, but its clock has not settled";
    }
    if (!core.get(CoreStatus::lock_stable)) return "frames arrive, but the lock is not stable";
    return text("frames arrive, but the ring is not closed (boundary descriptor %u)",
                static_cast<unsigned>(core.get(CoreStatus::bd)));
}

bool RingTest::poll(Member& member) {
    const auto report = member.node.poll(static_cast<std::uint32_t>(now_));
    if (!report.ok()) return fail(member.info.name + ": " + explain(report.error()));
    member.last = report.value();
    const bool was_ready = std::exchange(member.ready, is_ready(member));

    const Counts& step = member.last.counts;
    const bool pll_lost = member.last.events.get(IrqStatus::pll_lost);
    const bool clock_fault = member.last.events.get(IrqStatus::clock_fault);
    NodeCounts& sum = member.counts;
    sum.blocks += step.blocks;
    sum.line_code_errors += step.line_code_errors;
    sum.parity_errors += step.parity_errors;
    sum.frame_locks_lost += step.frame_locks_lost;
    sum.block_locks_lost += step.block_locks_lost;
    sum.plls_lost += pll_lost;
    sum.clock_faults += clock_fault;
    sum.interruptions += was_ready && !member.ready;
    if (phase_ != Phase::measuring) return true;

    std::string what;
    const auto add = [&](unsigned count, const char* name) {
        if (count) what += (what.empty() ? "" : ", ") + std::string(name) + ": " + number(count);
    };
    add(step.line_code_errors, "line code errors");
    add(step.parity_errors, "parity errors");
    add(step.frame_locks_lost, "losses of frame lock");
    add(step.block_locks_lost, "losses of block lock");
    add(pll_lost, "losses of the PLL lock");
    add(clock_fault, "faults of the clock chip");
    if (was_ready != member.ready) {
        what += (what.empty() ? "" : ", ") + (member.ready ? std::string("ready again") : "not ready: " + missing(member));
    }
    if (!what.empty()) event(member.info.name + ": " + what);
    return true;
}

/// About 48 frames of each node every 100 ms: recording is on from one step to the next.
bool RingTest::sample() {
    const bool begin = now_ >= next_sample_;
    if (begin) next_sample_ = now_ + sample_ms;
    for (Member& member : members_) {
        if (!begin && !member.sampling) continue;
        Error error = member.node.bus().write(Value<CaptureCtrl>().set(CaptureCtrl::streaming, begin));
        if (error == Error::none && member.sampling) {
            const std::uint64_t wrong = member.counts.wrong_content, unknown = member.counts.unknown_preambles;
            error = member.node.read_frames([&](const FrameRecord& record) { compare(member, record); });
            if (member.counts.wrong_content != wrong) event(member.info.name + ": wrong content in recorded frames");
            if (own_ring(member) && member.counts.unknown_preambles != unknown) {
                event(member.info.name + ": unknown preambles in recorded frames");
            }
        }
        member.sampling = begin;
        if (error != Error::none) return fail(member.info.name + ": " + explain(error));
    }
    return true;
}

void RingTest::compare(Member& member, const FrameRecord& record) {
    NodeCounts& counts = member.counts;
    ++counts.samples;
    counts.unknown_preambles += record.preamble == Preamble::unknown;
    if (!own_ring(member) || !record.parity_ok || record.streaming.size() != kPayload) return;
    ++counts.compared;
    counts.wrong_content += pattern_errors(record.streaming.subspan(settings_.audio ? kAudioBytes : 0)) != 0;
}

// ---- The ring ----

/// Once all slaves of this run send frames of their own, because the lock of the master is lost then
bool RingTest::close_ring() {
    if (closed_ || settings_.check_only) return true;
    for (Member& member : members_) {  // the master is the last one
        const Value<CoreStatus> core = member.last.core;
        if (member.info.role == Role::slave &&
            !(core.get(CoreStatus::forwarding) && core.get(CoreStatus::settled))) {
            return true;
        }
        if (member.info.role != Role::master || !core.get(CoreStatus::lock_stable)) continue;
        const Error error = member.node.close_ring(kBd);
        if (error == Error::wrong_state) return true;  // the lock was lost just now
        if (error != Error::none) return fail(member.info.name + ": " + explain(error));
        closed_ = true;
    }
    return true;
}

bool RingTest::start_audio() {
    const bool slave_speaks = has(Role::slave);
    bool first_slave = true;
    for (Member& member : members_) {
        const bool master = member.info.role == Role::master;
        const bool speaks = master || (member.info.role == Role::slave && std::exchange(first_slave, false));
        Error error = member.node.set_rx_slots(master && slave_speaks ? kFromSlave : kFromMaster, kBd);
        if (error == Error::none && speaks) {
            error = member.node.set_tx_slots(master ? kFromMaster : kFromSlave, kBd, static_cast<std::uint32_t>(now_));
        }
        if (error != Error::none) return fail(member.info.name + ": " + explain(error));
    }
    return true;
}

// ---- Results ----

void RingTest::event(const std::string& what) {
    if (events_.size() == event_limit) {
        ++more_events_;
        return;
    }
    events_.push_back({now_ - begin_, what});
    if (tell_) tell_(time_text(now_ - begin_, true) + "  " + what);
}

Verdict RingTest::verdict() const {
    if (phase_ != Phase::done || !reasons_.empty()) return Verdict::failed;
    if (settings_.check_only) return Verdict::passed;
    const bool enough = std::all_of(members_.begin(), members_.end(), [&](const Member& each) {
        return each.counts.ber_below() < settings_.ber_limit;
    });
    return enough ? Verdict::passed : Verdict::too_short;
}

std::string RingTest::progress() const {
    std::string result = time_text(measured_, false) + " measured";
    for (const Member& member : members_) {
        result += "; " + member.info.name + text(": %llu damaged frames, bit error rate below %.1e",
                                                 static_cast<unsigned long long>(member.counts.damaged_frames()),
                                                 member.counts.ber_below());
    }
    return result;
}

std::string RingTest::report(const std::string& date) const {
    static constexpr const char* kVerdicts[] = {"passed", "too short", "failed"};
    std::string result = "# OpenRing25 ring test\n\n**Result: " +
                         std::string(kVerdicts[static_cast<std::size_t>(verdict())]) + "**\n\n";
    for (const std::string& reason : reasons_) result += "- " + reason + "\n";
    if (verdict() == Verdict::too_short) {
        result += text("- no errors, but not enough bits to show a bit error rate below %.1e\n", settings_.ber_limit);
    }
    if (!result.ends_with("\n\n")) result += "\n";
    result += "| | |\n| :--- | :--- |\n| Begin | " + date + " |\n";
    result += "| Test | " + std::string(settings_.check_only ? "Port and clock only" : "Ring") + " |\n";
    if (!settings_.check_only) {
        result += std::string("| Audio | ") + (settings_.audio ? "on" : "off") + " |\n";
        result += "| Measured | " + time_text(measured_, false) + " |\n";
    }

    const auto row = [&](const char* name, const std::function<std::string(const Member&)>& cell) {
        result += std::string("| ") + name + " |";
        for (const Member& member : members_) result += " " + cell(member) + " |";
        result += "\n";
    };
    const auto count = [&](const char* name, std::uint64_t NodeCounts::*field) {
        row(name, [&](const Member& each) { return number(each.counts.*field); });
    };
    result += "\n## Nodes\n\n";
    row("", [](const Member& each) { return each.info.name; });
    row(":---", [](const Member&) { return std::string("---:"); });
    row("Role", [](const Member& each) { return std::string(name(each.info.role)); });
    row("Gateware", [](const Member& each) { return each.gateware.empty() ? std::string("unknown") : each.gateware; });
    row("Light", [](const Member& each) { return std::string(each.last.core.get(CoreStatus::light) ? "yes" : "no"); });
    if (!settings_.check_only) {
        row("Frame rate in kHz", [](const Member& each) { return std::string(name(each.last.rate)); });
        row("Frames received", [](const Member& each) { return number(16 * each.counts.blocks); });
        row("Frames per second", [&](const Member& each) {
            const double seconds = static_cast<double>(measured_) / 1000;
            return seconds > 0 ? text("%.1f", 16 * static_cast<double>(each.counts.blocks) / seconds) : "-";
        });
        count("Frames with line code errors", &NodeCounts::line_code_errors);
        count("Frames with parity errors only", &NodeCounts::parity_errors);
        row("Bit error rate, 95 % sure to be below", [](const Member& each) {
            return each.counts.blocks ? text("%.1e", each.counts.ber_below()) : "-";
        });
        count("Losses of frame lock", &NodeCounts::frame_locks_lost);
        count("Losses of block lock", &NodeCounts::block_locks_lost);
        count("Losses of the PLL lock", &NodeCounts::plls_lost);
        count("Faults of the clock chip", &NodeCounts::clock_faults);
        count("Interruptions", &NodeCounts::interruptions);
        count("Recorded frames", &NodeCounts::samples);
        count("- with an unknown preamble", &NodeCounts::unknown_preambles);
        count("- compared with the test pattern", &NodeCounts::compared);
        count("- with wrong content", &NodeCounts::wrong_content);
        result +=
            "\nA line code error arose on the link into the node that reports it. A parity error alone was "
            "usually passed on by a node before it.\n";
    }
    result += "\n## Events\n\n";
    if (events_.empty()) result += "None\n";
    for (const Event& each : events_) result += "- " + time_text(each.ms, true) + " " + each.text + "\n";
    if (more_events_) result += "- and " + number(more_events_) + " more\n";
    return result;
}

}  // namespace openring25::tools
