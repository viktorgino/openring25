// SPDX-License-Identifier: MIT
// Nodes that were heard on the control channel, specs/host_driver.md section 8.
#pragma once

#include <cstdint>
#include <optional>
#include <span>

#include "openring25/records.hpp"

namespace openring25 {

struct HeardNode {
    std::uint16_t address = 0;
    std::optional<std::uint8_t> position;  // on the ring, 0 is the TimingMaster
    std::uint32_t messages = 0;
    std::uint32_t last_ms = 0;
};

/// Not a list of all nodes: one that sends nothing is missing, and one that has left stays.
class NodeTable {
public:
    struct Counts {
        std::uint32_t damaged = 0;    // blocks with an error in frames 0 to 13
        std::uint32_t wrong_crc = 0;  // the others with a wrong CRC, whether it is checked or not
        std::uint32_t no_source = 0;  // blocks whose source is not the address of a node
        std::uint32_t missed = 0;     // messages of nodes for which there was no room
    };

    /// check_crc: ignore blocks with a wrong CRC. Its parameters are ASSUMED, so on a real ring all
    /// blocks may fail. Then only a table without the check shows anything.
    explicit NodeTable(std::span<HeardNode> memory, bool check_crc = true) : memory_(memory), check_crc_(check_crc) {}

    void add(const BlockRecord& block, std::uint32_t now_ms);
    void clear();
    [[nodiscard]] std::span<const HeardNode> nodes() const { return memory_.first(used_); }
    [[nodiscard]] const Counts& counts() const { return counts_; }

private:
    std::span<HeardNode> memory_;
    std::size_t used_ = 0;
    bool check_crc_;
    Counts counts_;
};

}  // namespace openring25
