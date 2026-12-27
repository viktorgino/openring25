// SPDX-License-Identifier: MIT
// Reading and writing registers, specs/host_driver.md section 3.
#pragma once

#include <cstddef>
#include <cstdint>
#include <span>

#include "openring25/registers.hpp"
#include "openring25/result.hpp"
#include "openring25/transport.hpp"

namespace openring25 {

class Bus {
public:
    static constexpr std::size_t max_words = 64;  // in one transfer

    explicit Bus(Transport& transport) : transport_(transport) {}

    /// Registers in a row, from this number on
    Error read(std::uint8_t number, std::span<std::uint32_t> words);
    Error write(std::uint8_t number, std::span<const std::uint32_t> words);
    /// The same register again and again
    Error read_fifo(std::uint8_t number, std::span<std::uint32_t> words);

    template <class Reg>
    Result<Value<Reg>> read() {
        std::uint32_t word = 0;
        const Error error = read(Reg::number, {&word, 1});
        if (error != Error::none) return error;
        return Value<Reg>(word);
    }
    template <class Reg>
    Error write(Value<Reg> value) {
        const std::uint32_t word = value.word();
        return write(Reg::number, {&word, 1});
    }

private:
    Error fetch(std::uint8_t command, std::uint8_t number, std::span<std::uint32_t> words);

    Transport& transport_;
};

}  // namespace openring25
