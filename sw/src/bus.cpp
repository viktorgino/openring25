// SPDX-License-Identifier: MIT
#include "openring25/bus.hpp"

#include <algorithm>
#include <array>

namespace openring25 {

namespace {
constexpr std::uint8_t kRead = 0x00, kReadSame = 0x40, kWrite = 0x80;
}

Error Bus::fetch(std::uint8_t command, std::uint8_t number, std::span<std::uint32_t> words) {
    std::array<std::uint8_t, 4 * max_words> bytes;
    while (!words.empty()) {
        const std::size_t count = std::min(words.size(), max_words);
        const std::array<std::uint8_t, 4> out{command, number, 0, 0};
        const auto in = std::span(bytes).first(4 * count);
        if (!transport_.transfer(out, in)) return Error::bus;
        for (std::size_t k = 0; k < count; ++k) {
            words[k] = std::uint32_t{in[4 * k]} << 24 | std::uint32_t{in[4 * k + 1]} << 16 |
                       std::uint32_t{in[4 * k + 2]} << 8 | std::uint32_t{in[4 * k + 3]};
        }
        words = words.subspan(count);
        if (command == kRead) number = static_cast<std::uint8_t>(number + count);
    }
    return Error::none;
}

Error Bus::read(std::uint8_t number, std::span<std::uint32_t> words) { return fetch(kRead, number, words); }

Error Bus::read_fifo(std::uint8_t number, std::span<std::uint32_t> words) {
    return fetch(kReadSame, number, words);
}

Error Bus::write(std::uint8_t number, std::span<const std::uint32_t> words) {
    std::array<std::uint8_t, 2 + 4 * max_words> out;
    while (!words.empty()) {
        const std::size_t count = std::min(words.size(), max_words);
        out[0] = kWrite;
        out[1] = number;
        for (std::size_t k = 0; k < count; ++k) {
            for (std::size_t byte = 0; byte < 4; ++byte) {
                out[2 + 4 * k + byte] = static_cast<std::uint8_t>(words[k] >> (24 - 8 * byte));
            }
        }
        if (!transport_.transfer(std::span(out).first(2 + 4 * count), {})) return Error::bus;
        words = words.subspan(count);
        number = static_cast<std::uint8_t>(number + count);
    }
    return Error::none;
}

}  // namespace openring25
