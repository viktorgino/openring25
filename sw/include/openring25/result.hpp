// SPDX-License-Identifier: MIT
// Errors of the driver, specs/host_driver.md section 4.
#pragma once

#include <cstdint>

namespace openring25 {

enum class [[nodiscard]] Error : std::uint8_t {
    none,
    bus,             // the transport reported a failure
    wrong_device,    // no OpenRing25 gateware answers
    wrong_version,   // its registers are not those this driver knows
    bad_argument,    // a setting is out of its range, nothing was written
    not_accepted,    // a register did not read back as it was written
    wrong_state,     // the call does not fit the state of the node, nothing was written
    no_transmitter,  // the gateware was built without a transmitter
    not_permitted,   // the caller gave no permit to send
    clock_fault,     // the clock chip did not answer
    timeout,         // the clock was not ready in time
    out_of_step,     // the words of a FIFO do not form records
};

/// A value, or the reason why there is none.
template <class T>
class [[nodiscard]] Result {
public:
    constexpr Result(const T& value) : value_(value) {}
    constexpr Result(Error error) : error_(error) {}

    [[nodiscard]] constexpr bool ok() const { return error_ == Error::none; }
    [[nodiscard]] constexpr Error error() const { return error_; }
    /// Only after ok(). Without it, a default value.
    [[nodiscard]] constexpr const T& value() const { return value_; }

private:
    T value_{};
    Error error_ = Error::none;
};

}  // namespace openring25
