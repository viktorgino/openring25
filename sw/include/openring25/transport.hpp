// SPDX-License-Identifier: MIT
// How the driver reaches the SPI port of the gateware, specs/host_driver.md section 3.
#pragma once

#include <cstdint>
#include <span>

namespace openring25 {

/// The caller implements this for its hardware: SPI mode 0, limits in specs/host_interface.md section 2.
class Transport {
public:
    /// One transfer with hspi_cs_n low from start to end: send out, then read in while sending 0.
    /// Returns false if it failed.
    virtual bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) = 0;

protected:
    Transport() = default;
    ~Transport() = default;
    Transport(const Transport&) = default;
    Transport& operator=(const Transport&) = default;
};

}  // namespace openring25
