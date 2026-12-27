// SPDX-License-Identifier: MIT
#include "openring25/slots.hpp"

#include "openring25/records.hpp"

namespace openring25 {

namespace {
bool fits(unsigned first, unsigned size, unsigned bd) {
    return bd >= lowest_valid_bd && bd <= 15 && size >= 1 && size <= 4 && first >= 1 && first + size - 1 <= 4 * bd;
}
}  // namespace

Error check_slots(const SlotSet& slots, unsigned bd, Direction direction) {
    ByteSet used;
    for (const Slot& slot : slots) {
        if (!slot.on()) continue;
        if (!fits(slot.first_byte, slot.size, bd)) return Error::bad_argument;
        for (std::size_t byte = slot.first_byte; byte < std::size_t{slot.first_byte} + slot.size; ++byte) {
            if (direction == Direction::to_ring && used[byte]) return Error::bad_argument;
            used[byte] = true;
        }
    }
    return Error::none;
}

ByteSet bytes_of(const SlotSet& slots) {
    ByteSet used;
    for (const Slot& slot : slots) {
        for (std::size_t k = 0; slot.on() && k < slot.size; ++k) {
            if (slot.first_byte + k < used.size()) used[slot.first_byte + k] = true;
        }
    }
    return used;
}

std::optional<Slot> find_free(unsigned size, unsigned bd, const ByteSet& in_use) {
    unsigned free = 0;  // bytes in a row up to this one
    for (unsigned byte = 1; fits(byte, 1, bd) && size >= 1 && size <= 4; ++byte) {
        free = in_use[byte] ? 0 : free + 1;
        if (free == size) return Slot{static_cast<std::uint8_t>(byte - size + 1), static_cast<std::uint8_t>(size)};
    }
    return std::nullopt;
}

std::array<std::uint32_t, 2> map_words(const SlotSet& slots) {
    std::array<std::uint32_t, 2> words{};
    for (std::size_t k = 0; k < slots.size(); ++k) {
        if (!slots[k].on()) continue;
        const std::uint32_t entry = (slots[k].size - 1u) << 6 | slots[k].first_byte;
        words[k / 4] |= entry << 8 * (k % 4);
    }
    return words;
}

}  // namespace openring25
