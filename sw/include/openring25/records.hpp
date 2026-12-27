// SPDX-License-Identifier: MIT
// Records of frames and control blocks, specs/host_driver.md section 9.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>

#include "openring25/registers.hpp"
#include "openring25/result.hpp"

namespace openring25 {

constexpr unsigned lowest_valid_bd = 6;  // below it the ring is not closed

enum class Preamble : std::uint8_t { unknown, block, frame, alternative };

/// The spans point into the reader and are valid until its next word.
struct FrameRecord {
    std::uint32_t header = 0;
    unsigned lost = 0;  // records missing before this one, modulo 256
    std::uint8_t sequence = 0;
    bool line_code_ok = false;  // without it there is no content, and bd and status are 0
    bool parity_ok = false;     // without it any bit of the content can be wrong
    Preamble preamble = Preamble::unknown;
    std::uint8_t bd = 0;
    std::uint8_t status = 0;
    std::span<const std::uint8_t> control;    // frame bytes 61 and 62
    std::span<const std::uint8_t> streaming;  // from byte 1 on
    std::span<const std::uint8_t> packet;     // from byte 4 * bd + 1 on
    std::span<const std::uint8_t> unsplit;    // bytes 1 to 60 with a bd below 6
};

struct BlockRecord {
    static constexpr std::uint32_t message_frames = 0x3FFF;  // frames 0 to 13, up to the CRC

    std::uint32_t header = 0;
    unsigned lost = 0;  // records missing before this one, modulo 1024
    std::uint16_t sequence = 0;
    std::uint16_t frame_errors = 0;  // bit k: frame k had a line code or parity error
    bool crc_ok = false;
    std::array<std::uint8_t, 32> bytes{};

    /// Fields of specs/control_channel.md section 4
    [[nodiscard]] std::uint16_t target() const { return word(4); }
    [[nodiscard]] std::uint16_t source() const { return word(6); }
    [[nodiscard]] std::uint8_t type() const { return bytes[8]; }
    [[nodiscard]] std::span<const std::uint8_t, 17> data() const { return std::span(bytes).subspan<9, 17>(); }
    [[nodiscard]] std::uint16_t ack() const { return word(28); }

private:
    [[nodiscard]] std::uint16_t word(std::size_t place) const {
        return static_cast<std::uint16_t>(bytes[place] << 8 | bytes[place + 1]);
    }
};

/// Puts records together from the words of CAPTURE_DATA.
class FrameReader {
public:
    /// The settings with which the frames are recorded. Forgets a record that has begun.
    void reset(Value<CaptureCtrl> selected);
    void reset() { reset(selected_); }
    /// A record if this was its last word. After out_of_step only reset helps.
    Result<std::optional<FrameRecord>> push(std::uint32_t word);

private:
    [[nodiscard]] FrameRecord finish();

    Value<CaptureCtrl> selected_;
    FrameRecord record_;
    std::array<std::uint8_t, 64> bytes_{};
    std::size_t expected_ = 0, words_ = 0;  // of the body
    std::optional<std::uint8_t> last_;      // sequence number
    bool broken_ = false;
};

/// Puts records together from the words of CONTROL_DATA.
class BlockReader {
public:
    void reset();
    Result<std::optional<BlockRecord>> push(std::uint32_t word);

private:
    BlockRecord record_;
    std::size_t words_ = 0;  // of the present record, with its header
    std::optional<std::uint16_t> last_;
    bool broken_ = false;
};

}  // namespace openring25
