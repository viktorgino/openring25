// SPDX-License-Identifier: MIT
// Records, slots and the table of nodes, without the gateware.
#include <catch2/catch_test_macros.hpp>
#include <vector>

#include "openring25/node_table.hpp"
#include "openring25/records.hpp"
#include "openring25/slots.hpp"

using namespace openring25;

namespace {
constexpr std::uint32_t kGood = 3u << 25;  // line code and parity

Value<CaptureCtrl> selection(bool streaming, bool packet, bool control) {
    Value<CaptureCtrl> selected;
    selected.set(CaptureCtrl::streaming, streaming).set(CaptureCtrl::packet, packet);
    return selected.set(CaptureCtrl::control, control);
}

std::uint32_t frame_header(unsigned words, unsigned bd, unsigned sequence, std::uint32_t flags = kGood) {
    return words << 27 | flags | bd << 16 | sequence;
}

BlockRecord message(std::uint16_t source, bool crc_ok = true, std::uint16_t errors = 0) {
    BlockRecord block;
    block.bytes[6] = static_cast<std::uint8_t>(source >> 8);
    block.bytes[7] = static_cast<std::uint8_t>(source);
    block.crc_ok = crc_ok;
    block.frame_errors = errors;
    return block;
}
}  // namespace

TEST_CASE("a frame record is divided at its boundary descriptor") {
    FrameReader reader;
    reader.reset(selection(true, true, true));
    REQUIRE(reader.push(frame_header(16, 6, 0, kGood | 2u << 22 | 0x55u << 9)).ok());
    std::optional<FrameRecord> record;
    for (std::uint32_t k = 0; k < 16; ++k) {
        CHECK_FALSE(record);
        const auto result = reader.push(k == 0 ? 0xABCD0000 : k * 0x01010101);
        REQUIRE(result.ok());
        record = result.value();
    }
    REQUIRE(record);
    CHECK((record->line_code_ok && record->parity_ok));
    CHECK(record->preamble == Preamble::frame);
    CHECK(record->status == 0x55);
    CHECK((record->control.size() == 2 && record->control[0] == 0xAB && record->control[1] == 0xCD));
    CHECK((record->streaming.size() == 24 && record->streaming[0] == 1 && record->streaming[23] == 6));
    CHECK((record->packet.size() == 36 && record->packet[0] == 7 && record->packet[35] == 15));
    CHECK(record->unsplit.empty());
}

TEST_CASE("the parts of a frame that were not selected are missing") {
    struct Case {
        Value<CaptureCtrl> selected;
        unsigned bd, words;
        std::size_t control, streaming, packet, unsplit;
    };
    for (const Case& c : {
             Case{selection(true, false, false), 11, 11, 0, 44, 0, 0},
             Case{selection(false, true, false), 11, 4, 0, 0, 16, 0},
             Case{selection(false, true, true), 15, 1, 2, 0, 0, 0},
             Case{selection(false, false, true), 11, 1, 2, 0, 0, 0},
             Case{selection(false, true, false), 5, 15, 0, 0, 0, 60},
             Case{selection(true, true, true), 0, 16, 2, 0, 0, 60},
             Case{selection(false, false, true), 4, 1, 2, 0, 0, 0},
         }) {
        FrameReader reader;
        reader.reset(c.selected);
        auto result = reader.push(frame_header(c.words, c.bd, 0));
        for (unsigned k = 0; k < c.words; ++k) result = reader.push(k);
        REQUIRE((result.ok() && result.value()));
        const FrameRecord& record = *result.value();
        CHECK(record.control.size() == c.control);
        CHECK(record.streaming.size() == c.streaming);
        CHECK(record.packet.size() == c.packet);
        CHECK(record.unsplit.size() == c.unsplit);
    }
}

TEST_CASE("gaps in the sequence numbers are counted") {
    FrameReader reader;
    reader.reset(selection(false, false, true));
    const auto lost = [&](unsigned sequence) {
        const auto result = reader.push(sequence);  // damaged frames: a header only, which can be 0
        REQUIRE((result.ok() && result.value()));
        return result.value()->lost;
    };
    CHECK(lost(250) == 0);  // nobody knows what was before the first one
    CHECK(lost(251) == 0);
    CHECK(lost(254) == 2);
    CHECK(lost(0) == 1);
    CHECK(lost(0) == 255);
    reader.reset(selection(false, false, true));
    CHECK(lost(9) == 0);

    BlockReader blocks;
    const auto lost_blocks = [&](std::uint32_t sequence) {
        auto result = blocks.push(8u << 27 | sequence << 16);
        for (int k = 0; k < 8; ++k) {
            CHECK_FALSE(result.value());
            result = blocks.push(0);
        }
        REQUIRE((result.ok() && result.value()));
        return result.value()->lost;
    };
    CHECK(lost_blocks(1020) == 0);
    CHECK(lost_blocks(1021) == 0);
    CHECK(lost_blocks(3) == 5);
    CHECK(lost_blocks(304) == 300);
}

TEST_CASE("words that do not form records are noticed, until the next reset") {
    FrameReader frames;
    frames.reset(selection(true, false, false));
    CHECK(frames.push(frame_header(10, 11, 0)).error() == Error::out_of_step);
    CHECK(frames.push(frame_header(0, 0, 0, 0)).error() == Error::out_of_step);
    frames.reset(selection(true, false, false));
    CHECK(frames.push(frame_header(0, 0, 0, 0)).ok());
    CHECK(frames.push(frame_header(1, 0, 0, 0)).error() == Error::out_of_step);

    BlockReader blocks;
    CHECK(blocks.push(0).error() == Error::out_of_step);
    CHECK(blocks.push(8u << 27).error() == Error::out_of_step);
    blocks.reset();
    CHECK(blocks.push(8u << 27).ok());
}

TEST_CASE("slots must fit into the streaming part") {
    const auto check = [](Slot slot, unsigned bd) { return check_slots({slot}, bd, Direction::from_ring); };
    CHECK(check({1, 4}, 6) == Error::none);
    CHECK(check({21, 4}, 6) == Error::none);
    CHECK(check({22, 4}, 6) == Error::bad_argument);
    CHECK(check({60, 1}, 15) == Error::none);
    CHECK(check({60, 2}, 15) == Error::bad_argument);
    CHECK(check({63, 1}, 15) == Error::bad_argument);
    CHECK(check({1, 0}, 15) == Error::bad_argument);
    CHECK(check({1, 5}, 15) == Error::bad_argument);
    CHECK(check({1, 1}, 5) == Error::bad_argument);
    CHECK(check({1, 1}, 16) == Error::bad_argument);
    CHECK(check({0, 9}, 0) == Error::none);  // off

    const SlotSet overlap{Slot{1, 4}, Slot{}, Slot{4, 2}};
    CHECK(check_slots(overlap, 15, Direction::from_ring) == Error::none);
    CHECK(check_slots(overlap, 15, Direction::to_ring) == Error::bad_argument);
    CHECK(check_slots({Slot{1, 4}, Slot{5, 2}}, 15, Direction::to_ring) == Error::none);
}

TEST_CASE("free places are found") {
    CHECK(find_free(2, 6, {}) == Slot{1, 2});
    const ByteSet used = bytes_of({Slot{1, 2}, Slot{4, 3}});
    CHECK(used.count() == 5);
    CHECK(find_free(1, 6, used) == Slot{3, 1});
    CHECK(find_free(2, 6, used) == Slot{7, 2});
    ByteSet most;
    for (std::size_t k = 1; k <= 21; ++k) most.set(k);
    CHECK(find_free(3, 6, most) == Slot{22, 3});
    CHECK_FALSE(find_free(4, 6, most));
    CHECK(find_free(4, 7, most) == Slot{22, 4});
    CHECK_FALSE(find_free(1, 5, {}));
    CHECK_FALSE(find_free(0, 15, {}));
    CHECK_FALSE(find_free(5, 15, {}));
}

TEST_CASE("slot maps have the format of the registers") {
    const auto words = map_words({Slot{1, 1}, Slot{60, 4}, Slot{}, Slot{5, 2}, Slot{}, Slot{}, Slot{}, Slot{9, 3}});
    CHECK(words[0] == 0x4500FC01);
    CHECK(words[1] == 0x89000000);
}

TEST_CASE("nodes are found by the source addresses of their messages") {
    std::array<HeardNode, 3> memory;
    NodeTable table(memory);
    table.add(message(0x0102), 10);
    table.add(message(0x043F), 20);
    table.add(message(0x0102), 30);
    table.add(message(0x0180), 40);
    REQUIRE(table.nodes().size() == 3);
    CHECK((table.nodes()[0].address == 0x0102 && table.nodes()[0].messages == 2 && table.nodes()[0].last_ms == 30));
    CHECK(table.nodes()[0].position == 2);
    CHECK(table.nodes()[1].position == 63);
    CHECK_FALSE(table.nodes()[2].position);

    table.add(message(0x0500), 50);  // no room
    table.add(message(0x0180), 60);
    CHECK(table.nodes()[2].last_ms == 60);
    CHECK(table.counts().missed == 1);

    for (const std::uint16_t address : {0x0000, 0x000F, 0x0300, 0x03C8, 0x03FF, 0x0440, 0x04FF, 0x0FF0, 0x1000, 0xFFFF}) {
        table.add(message(address), 70);
    }
    CHECK(table.counts().no_source == 10);
    table.clear();
    CHECK((table.nodes().empty() && table.counts().no_source == 0));
}

TEST_CASE("damaged messages do not count") {
    std::array<HeardNode, 4> memory;
    NodeTable strict(memory);
    strict.add(message(0x0101, false), 0);
    strict.add(message(0x0102, true, 1u << 13), 0);
    strict.add(message(0x0103, true, 1u << 14), 0);  // the message was complete before
    REQUIRE(strict.nodes().size() == 1);
    CHECK(strict.nodes()[0].address == 0x0103);
    CHECK((strict.counts().wrong_crc == 1 && strict.counts().damaged == 1));

    NodeTable open(memory, false);
    open.add(message(0x0101, false), 0);
    open.add(message(0x0102, false, 1), 0);
    CHECK(open.nodes().size() == 1);
    CHECK((open.counts().wrong_crc == 1 && open.counts().damaged == 1));
}
