// SPDX-License-Identifier: MIT
#include "capture_file.hpp"

namespace openring25::tools {

namespace {
constexpr std::uint32_t kMicroseconds = 0xA1B2C3D4;  // pcap with this resolution, big-endian
constexpr std::uint32_t kUser0 = 147;                // link type for private use
constexpr std::uint32_t kLongest = 256;              // more than any record
constexpr std::uint8_t kFormat = 1, kFrame = 1, kBlock = 2;

void append(std::vector<std::uint8_t>& bytes, std::uint32_t word) {
    for (int shift = 24; shift >= 0; shift -= 8) bytes.push_back(static_cast<std::uint8_t>(word >> shift));
}

void append(std::vector<std::uint8_t>& bytes, std::span<const std::uint8_t> more) {
    bytes.insert(bytes.end(), more.begin(), more.end());
}

void write(std::ostream& out, const std::vector<std::uint8_t>& bytes) {
    out.write(reinterpret_cast<const char*>(bytes.data()), static_cast<std::streamsize>(bytes.size()));
}
}  // namespace

std::vector<std::uint8_t> packet(const FrameRecord& record, Value<CaptureCtrl> selected) {
    const unsigned parts = selected.get(CaptureCtrl::streaming) | selected.get(CaptureCtrl::packet) << 1 |
                           selected.get(CaptureCtrl::control) << 2;
    std::vector<std::uint8_t> bytes{kFormat, kFrame, static_cast<std::uint8_t>(parts), 0};
    append(bytes, record.header);
    append(bytes, record.control);
    if (!record.control.empty()) bytes.insert(bytes.end(), 2, 0);  // it fills a word
    append(bytes, record.unsplit);
    append(bytes, record.streaming);
    append(bytes, record.packet);
    return bytes;
}

std::vector<std::uint8_t> packet(const BlockRecord& record) {
    std::vector<std::uint8_t> bytes{kFormat, kBlock, 0, 0};
    append(bytes, record.header);
    append(bytes, record.bytes);
    return bytes;
}

CaptureFile::CaptureFile(std::ostream& out) : out_(out) {
    std::vector<std::uint8_t> header;
    append(header, kMicroseconds);
    append(header, 2u << 16 | 4);  // version 2.4
    append(header, 0);             // time zone, not in use
    append(header, 0);             // accuracy, not in use
    append(header, kLongest);
    append(header, kUser0);
    write(out_, header);
}

void CaptureFile::add(std::uint64_t time_us, const std::vector<std::uint8_t>& packet) {
    std::vector<std::uint8_t> header;
    append(header, static_cast<std::uint32_t>(time_us / 1'000'000));
    append(header, static_cast<std::uint32_t>(time_us % 1'000'000));
    append(header, static_cast<std::uint32_t>(packet.size()));  // in the file
    append(header, static_cast<std::uint32_t>(packet.size()));  // on the ring side
    write(out_, header);
    write(out_, packet);
}

}  // namespace openring25::tools
