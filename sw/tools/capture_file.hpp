// SPDX-License-Identifier: MIT
// Writes records into a pcap file for Wireshark, specs/host_driver.md section 10.
#pragma once

#include <cstdint>
#include <ostream>
#include <vector>

#include "openring25/records.hpp"

namespace openring25::tools {

/// The content of one packet in the file
std::vector<std::uint8_t> packet(const FrameRecord& record, Value<CaptureCtrl> selected);
std::vector<std::uint8_t> packet(const BlockRecord& record);

class CaptureFile {
public:
    explicit CaptureFile(std::ostream& out);
    /// time_us: since 1970
    void add(std::uint64_t time_us, const std::vector<std::uint8_t>& packet);

private:
    std::ostream& out_;
};

}  // namespace openring25::tools
