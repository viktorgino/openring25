// SPDX-License-Identifier: MIT
#include "sniffer.hpp"

#include <algorithm>
#include <utility>

namespace openring25::tools {

namespace {
constexpr unsigned kBlockFrames = 16;
}

Sniffer::Sniffer(Transport& transport, std::ostream& out, const SnifferSettings& settings,
                 std::function<std::uint64_t()> clock)
    : node_(transport), file_(out), settings_(settings), clock_(std::move(clock)), nodes_(memory_, settings.check_crc) {}

Error Sniffer::start() {
    Settings settings;  // the role is listener
    settings.rate = settings_.rate;
    settings.capture = settings_.frames;
    settings.control_blocks = settings_.blocks;
    settings.stable = settings_.stable;
    return node_.start(settings, now_ms());
}

Error Sniffer::step() {
    const auto report = node_.poll(now_ms());
    if (!report.ok()) return report.error();
    report_ = report.value();

    packets_.clear();
    const Error error = read();
    std::stable_sort(packets_.begin(), packets_.end(), [](const Packet& a, const Packet& b) { return a.time < b.time; });
    for (const Packet& each : packets_) {
        last_time_ = std::max(last_time_, static_cast<std::uint64_t>(each.time));
        file_.add(last_time_, each.bytes);
    }
    if (error != Error::out_of_step) return error;
    ++counts_.restarts;
    return start();
}

/// The blocks first. A block whose time falls before the frames of the last read gets a later one in the
/// file. The frames keep theirs, which are more exact.
Error Sniffer::read() {
    const double frame_us = report_.rate == Rate::khz_48 ? 1e6 / 48'000 : 1e6 / 44'100;
    std::uint64_t now = clock_();
    double time = 0;  // since the last record of the read before
    Error error = node_.read_blocks([&](const BlockRecord& record) {
        time += frame_us * kBlockFrames * (1 + record.lost);
        packets_.push_back({time, packet(record)});
        ++counts_.blocks;
        counts_.blocks_lost += record.lost;
        nodes_.add(record, static_cast<std::uint32_t>(now / 1000));
    });
    set_times(0, now, report_.events.get(IrqStatus::control_dropped), last_block_);
    if (error != Error::none) return error;

    const std::size_t first = packets_.size();
    now = clock_();
    time = 0;
    error = node_.read_frames([&](const FrameRecord& record) {
        time += frame_us * (1 + record.lost);
        packets_.push_back({time, packet(record, settings_.frames)});
        ++counts_.frames;
        counts_.frames_lost += record.lost;
    });
    set_times(first, now, report_.events.get(IrqStatus::capture_dropped), last_frame_);
    return error;
}

/// The newest record came just before the read. But if the FIFO was full, later ones are missing and
/// nobody knows yet how many. Then the times go on from the read before.
void Sniffer::set_times(std::size_t first, std::uint64_t now, bool dropped, double& last) {
    if (packets_.size() == first) return;
    const double shift = dropped && last > 0 ? last : static_cast<double>(now) - packets_.back().time;
    for (std::size_t k = first; k < packets_.size(); ++k) packets_[k].time += shift;
    last = packets_.back().time;
}

}  // namespace openring25::tools
