// SPDX-License-Identifier: MIT
// Records what a listener hears, specs/host_driver.md section 10.
#pragma once

#include <array>
#include <cstdint>
#include <functional>
#include <ostream>
#include <vector>

#include "capture_file.hpp"
#include "openring25/node.hpp"
#include "openring25/node_table.hpp"

namespace openring25::tools {

struct SnifferSettings {
    Rate rate = Rate::automatic;
    Value<CaptureCtrl> frames{};  // which parts of the frames, none by default
    bool blocks = true;
    bool check_crc = true;  // for the table of nodes. The file has all blocks.
    Value<StableLimit> stable{};
};

struct SnifferCounts {
    std::uint64_t frames = 0, frames_lost = 0;
    std::uint64_t blocks = 0, blocks_lost = 0;
    unsigned restarts = 0;  // after words that did not form records
};

class Sniffer {
public:
    /// clock: microseconds since 1970, must never go back
    Sniffer(Transport& transport, std::ostream& out, const SnifferSettings& settings,
            std::function<std::uint64_t()> clock);

    Error start();
    /// Reads and writes all that is there. Call it at least every 5 ms.
    Error step();

    [[nodiscard]] const Report& report() const { return report_; }  // of the last step
    [[nodiscard]] const SnifferCounts& counts() const { return counts_; }
    [[nodiscard]] const NodeTable& nodes() const { return nodes_; }

private:
    struct Packet {
        double time;  // in microseconds
        std::vector<std::uint8_t> bytes;
    };

    [[nodiscard]] std::uint32_t now_ms() const { return static_cast<std::uint32_t>(clock_() / 1000); }
    Error read();
    void set_times(std::size_t first, std::uint64_t now, bool dropped, double& last);

    Node node_;
    CaptureFile file_;
    SnifferSettings settings_;
    std::function<std::uint64_t()> clock_;
    std::array<HeardNode, 256> memory_;
    NodeTable nodes_;
    Report report_;
    SnifferCounts counts_;
    std::vector<Packet> packets_;  // of this step
    double last_frame_ = 0, last_block_ = 0;  // times of the newest records, 0: none yet
    std::uint64_t last_time_ = 0;             // in the file
};

}  // namespace openring25::tools
