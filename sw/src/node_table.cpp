// SPDX-License-Identifier: MIT
#include "openring25/node_table.hpp"

#include <algorithm>

namespace openring25 {

namespace {
constexpr bool within(std::uint16_t address, unsigned first, unsigned last) {
    return address >= first && address <= last;
}
/// Ranges of specs/control_channel.md section 7
constexpr bool has_position(std::uint16_t address) {
    return within(address, 0x0100, 0x013F) || within(address, 0x0400, 0x043F);
}
constexpr bool is_node(std::uint16_t address) {
    return has_position(address) || within(address, 0x0010, 0x00FF) || within(address, 0x0140, 0x02FF) ||
           within(address, 0x0500, 0x0FEF);
}
}  // namespace

void NodeTable::add(const BlockRecord& block, std::uint32_t now_ms) {
    if (block.frame_errors & BlockRecord::message_frames) {
        ++counts_.damaged;
        return;
    }
    if (!block.crc_ok) {
        ++counts_.wrong_crc;
        if (check_crc_) return;
    }
    const std::uint16_t address = block.source();
    if (!is_node(address)) {
        ++counts_.no_source;
        return;
    }
    const auto known = memory_.first(used_);
    auto node = std::find_if(known.begin(), known.end(), [&](const HeardNode& n) { return n.address == address; });
    if (node == known.end()) {
        if (used_ == memory_.size()) {
            ++counts_.missed;
            return;
        }
        HeardNode& added = memory_[used_++];
        added = {};
        added.address = address;
        if (has_position(address)) added.position = static_cast<std::uint8_t>(address & 0x3F);
        added.messages = 1;
        added.last_ms = now_ms;
        return;
    }
    ++node->messages;
    node->last_ms = now_ms;
}

void NodeTable::clear() {
    used_ = 0;
    counts_ = {};
}

}  // namespace openring25
