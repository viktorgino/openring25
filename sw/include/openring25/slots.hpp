// SPDX-License-Identifier: MIT
// Places of the audio slots in a frame, specs/host_driver.md section 7.
#pragma once

#include <array>
#include <bitset>
#include <cstdint>
#include <optional>
#include <span>

#include "openring25/result.hpp"

namespace openring25 {

constexpr std::size_t slot_count = 8;

struct Slot {
    std::uint8_t first_byte = 0;  // 1 to 60, or 0 for a slot that is off
    std::uint8_t size = 2;        // bytes, 1 to 4

    [[nodiscard]] constexpr bool on() const { return first_byte != 0; }
    constexpr bool operator==(const Slot&) const = default;
};
using SlotSet = std::array<Slot, slot_count>;

enum class Direction : std::uint8_t { from_ring, to_ring };

/// Frame bytes 1 to 60. Bit 0 is not used.
using ByteSet = std::bitset<61>;

/// Error::bad_argument if a slot does not fit into the streaming part of a frame with this boundary
/// descriptor, or if two slots to the ring share a byte.
Error check_slots(const SlotSet& slots, unsigned bd, Direction direction);

/// The bytes that the slots use
ByteSet bytes_of(const SlotSet& slots);

/// The lowest place for a slot of this size among the streaming bytes that are not in use. Name the
/// bytes that other nodes use as well: the driver cannot know them.
std::optional<Slot> find_free(unsigned size, unsigned bd, const ByteSet& in_use);

/// The two registers of RX_MAP or TX_MAP
std::array<std::uint32_t, 2> map_words(const SlotSet& slots);

}  // namespace openring25
