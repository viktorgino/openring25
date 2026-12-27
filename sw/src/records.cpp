// SPDX-License-Identifier: MIT
#include "openring25/records.hpp"

namespace openring25 {

namespace {
constexpr std::size_t kQuadlets = 15;  // bytes 1 to 60

void put(std::span<std::uint8_t> bytes, std::uint32_t word) {
    for (std::size_t k = 0; k < 4; ++k) bytes[k] = static_cast<std::uint8_t>(word >> (24 - 8 * k));
}

/// Words that follow the header
std::size_t body_words(Value<CaptureCtrl> selected, bool line_code_ok, unsigned bd) {
    if (!line_code_ok) return 0;
    const bool streaming = selected.get(CaptureCtrl::streaming), packet = selected.get(CaptureCtrl::packet);
    std::size_t words = selected.get(CaptureCtrl::control) ? 1 : 0;
    if (bd < lowest_valid_bd) return words + (streaming || packet ? kQuadlets : 0);
    return words + (streaming ? bd : 0) + (packet ? kQuadlets - bd : 0);
}
}  // namespace

// ---- Frames ----

void FrameReader::reset(Value<CaptureCtrl> selected) {
    *this = {};
    selected_ = selected;
}

Result<std::optional<FrameRecord>> FrameReader::push(std::uint32_t word) {
    if (broken_) return Error::out_of_step;
    if (words_ < expected_) {
        put(std::span(bytes_).subspan(4 * words_, 4), word);
        ++words_;
    } else {
        record_ = {};
        record_.header = word;
        record_.sequence = static_cast<std::uint8_t>(word);
        record_.line_code_ok = word >> 26 & 1;
        record_.parity_ok = word >> 25 & 1;
        record_.preamble = static_cast<Preamble>(word >> 22 & 3);
        record_.bd = word >> 16 & 15;
        record_.status = word >> 9 & 0x7F;
        record_.lost = last_ ? (record_.sequence - *last_ - 1u) & 0xFF : 0;
        last_ = record_.sequence;
        words_ = 0;
        expected_ = body_words(selected_, record_.line_code_ok, record_.bd);
        if (word >> 27 != expected_) {
            broken_ = true;
            return Error::out_of_step;
        }
    }
    if (words_ < expected_) return std::optional<FrameRecord>();
    return std::optional(finish());
}

FrameRecord FrameReader::finish() {
    auto rest = std::span<const std::uint8_t>(bytes_).first(4 * expected_);
    if (!rest.empty() && selected_.get(CaptureCtrl::control)) {
        record_.control = rest.first(2);
        rest = rest.subspan(4);
    }
    if (record_.bd < lowest_valid_bd) {
        record_.unsplit = rest;
    } else {
        const std::size_t streaming = selected_.get(CaptureCtrl::streaming) && !rest.empty() ? 4u * record_.bd : 0;
        record_.streaming = rest.first(streaming);
        record_.packet = rest.subspan(streaming);
    }
    return record_;
}

// ---- Control blocks ----

void BlockReader::reset() { *this = {}; }

Result<std::optional<BlockRecord>> BlockReader::push(std::uint32_t word) {
    if (broken_) return Error::out_of_step;
    if (words_ > 0) {
        put(std::span(record_.bytes).subspan(4 * (words_ - 1), 4), word);
        if (++words_ < 9) return std::optional<BlockRecord>();
        words_ = 0;
        return std::optional(record_);
    }
    if (word >> 27 != 8) {
        broken_ = true;
        return Error::out_of_step;
    }
    record_.header = word;
    record_.crc_ok = word >> 26 & 1;
    record_.sequence = word >> 16 & 0x3FF;
    record_.frame_errors = static_cast<std::uint16_t>(word);
    record_.lost = last_ ? (record_.sequence - *last_ - 1u) & 0x3FF : 0;
    last_ = record_.sequence;
    words_ = 1;
    return std::optional<BlockRecord>();
}

}  // namespace openring25
