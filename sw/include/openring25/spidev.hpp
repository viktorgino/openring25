// SPDX-License-Identifier: MIT
// The SPI port of a Linux computer, for example /dev/spidev0.0. In the library openring25_spidev.
#pragma once

#include <cstdint>
#include <span>

#include "openring25/transport.hpp"

namespace openring25 {

/// Chip select is hspi_cs_n. The times around it in specs/host_interface.md section 2 depend on the
/// driver of the computer's SPI port, so check them once with an oscilloscope.
class Spidev final : public Transport {
public:
    static constexpr std::uint32_t fastest_read = 12'500'000;  // Hz

    Spidev() = default;
    ~Spidev() { close(); }
    Spidev(const Spidev&) = delete;
    Spidev& operator=(const Spidev&) = delete;

    /// Returns false and leaves the reason in errno if the device cannot be used.
    bool open(const char* path, std::uint32_t hz = 10'000'000);
    void close();
    bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) override;

private:
    int file_ = -1;
    std::uint32_t hz_ = 0;
};

}  // namespace openring25
