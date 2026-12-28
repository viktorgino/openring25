// SPDX-License-Identifier: MIT
#include "names.hpp"

namespace openring25::tools {

const char* explain(Error error) {
    switch (error) {
        case Error::none: return "no error";
        case Error::bus: return "the SPI transfer failed";
        case Error::wrong_device: return "no OpenRing25 board answers";
        case Error::wrong_version: return "the gateware has another register version";
        case Error::not_accepted: return "a register does not keep its value";
        case Error::no_transmitter: return "the gateware was built without a transmitter (ALLOW_TX = 0)";
        case Error::not_permitted: return "there is no permit to send";
        case Error::clock_fault: return "the clock chip of the board does not answer";
        case Error::timeout: return "the clock of the board does not start";
        case Error::out_of_step: return "the records of the frames cannot be read";
        case Error::bad_argument:
        case Error::wrong_state: break;
    }
    return "internal error";
}

const char* name(Role role) {
    switch (role) {
        case Role::bypass: return "bypass";
        case Role::slave: return "slave";
        case Role::master: return "master";
        case Role::listener: break;
    }
    return "listener";
}

const char* name(Rate rate) {
    return rate == Rate::khz_48 ? "48" : rate == Rate::khz_44_1 ? "44.1" : "automatic";
}

}  // namespace openring25::tools
