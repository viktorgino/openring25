// SPDX-License-Identifier: MIT
// The sniffer on the simulated board. Its file must have what the ring sent.
#include <algorithm>
#include <cmath>
#include <sstream>
#include <vector>

#include "bench.hpp"
#include "sniffer.hpp"

using namespace openring25;
using sim::kMs;
using sim::kUs;

namespace {

constexpr std::uint64_t kDate = 1'800'000'000'123'456;  // any, in microseconds since 1970
constexpr std::size_t kFrames = std::size(vectors::running_frames), kBlocks = kFrames / 16;

struct Packet {
    std::uint64_t time;
    std::string bytes;
    [[nodiscard]] unsigned at(std::size_t place) const { return static_cast<unsigned char>(bytes.at(place)); }
    [[nodiscard]] bool has(std::size_t place, const std::uint8_t* wanted, std::size_t size) const {
        REQUIRE(bytes.size() >= place + size);
        return std::equal(wanted, wanted + size, bytes.begin() + static_cast<std::ptrdiff_t>(place),
                          [](std::uint8_t a, char b) { return a == static_cast<std::uint8_t>(b); });
    }
};

std::vector<Packet> read_file(const std::string& file) {
    using namespace std::string_literals;
    const auto word = [&](std::size_t place) {
        std::uint32_t value = 0;
        for (std::size_t k = 0; k < 4; ++k) value = value << 8 | static_cast<unsigned char>(file.at(place + k));
        return value;
    };
    REQUIRE(file.substr(0, 24) == "\xA1\xB2\xC3\xD4\0\2\0\4\0\0\0\0\0\0\0\0\0\0\1\0\0\0\0\x93"s);
    std::vector<Packet> packets;
    for (std::size_t place = 24; place < file.size();) {
        REQUIRE(word(place + 4) < 1'000'000);
        const std::uint32_t size = word(place + 8);
        REQUIRE(word(place + 12) == size);
        packets.push_back({word(place) * std::uint64_t{1'000'000} + word(place + 4), file.substr(place + 16, size)});
        place += 16 + size;
        REQUIRE(place <= file.size());
    }
    return packets;
}

struct SnifferBench {
    sim::Board board;
    std::ostringstream file;
    tools::Sniffer sniffer;

    explicit SnifferBench(tools::SnifferSettings settings)
        : sniffer(board, file, (settings.stable.set(StableLimit::n_stable, 64), settings),
                  [this] { return kDate + static_cast<std::uint64_t>(board.now() / kUs); }) {
        REQUIRE(sniffer.start() == Error::none);
    }
    void run(int ms) {
        for (int k = 0; k < ms; ++k) {
            board.run(kMs);
            REQUIRE(sniffer.step() == Error::none);
        }
    }
};

/// Which parts are recorded in these tests. Streaming bytes need more than the SPI port can carry.
tools::SnifferSettings packet_and_control() {
    tools::SnifferSettings settings;
    settings.frames.set(CaptureCtrl::packet, true).set(CaptureCtrl::control, true);
    return settings;
}

bool same_content(const Packet& packet, std::size_t frame) {
    const std::uint8_t* bytes = vectors::running_frames[frame % kFrames].bytes;
    return packet.has(8, bytes + 60, 2) && packet.has(12, bytes + 44, 16);  // the BD is 11
}

std::size_t find_frame(const Packet& packet) {
    std::size_t place = 0;
    while (place < kFrames && !same_content(packet, place)) ++place;
    REQUIRE(place < kFrames);
    return place;
}

}  // namespace

TEST_CASE("a frame goes into the file as it came out of the FIFO") {
    const auto [parts, bd, words] = GENERATE(
        std::tuple{7u, 11u, 16u}, std::tuple{3u, 11u, 15u}, std::tuple{1u, 11u, 11u}, std::tuple{2u, 11u, 4u},
        std::tuple{4u, 11u, 1u}, std::tuple{7u, 4u, 16u}, std::tuple{2u, 4u, 15u}, std::tuple{7u, 15u, 16u});
    const Value<CaptureCtrl> selected(parts);
    FrameReader reader;
    reader.reset(selected);
    std::string wanted{1, 1, static_cast<char>(parts), 0};
    std::vector<std::uint8_t> bytes;
    for (std::uint32_t k = 0; k <= words; ++k) {
        std::uint32_t word = k == 0 ? words << 27 | 3u << 25 | bd << 16 | 0x5A : 0x01020300 + k;
        if (k == 1 && parts & 4) word = 0xC0C1'0000;  // the control bytes
        for (int shift = 24; shift >= 0; shift -= 8) wanted.push_back(static_cast<char>(word >> shift));
        const auto record = reader.push(word);
        REQUIRE(record.ok());
        REQUIRE(record.value().has_value() == (k == words));
        if (record.value()) bytes = tools::packet(*record.value(), selected);
    }
    CHECK(std::string(bytes.begin(), bytes.end()) == wanted);
}

TEST_CASE("the sniffer writes the frames and control blocks of the ring") {
    SnifferBench bench(packet_and_control());
    bench.board.play(vectors::running_uis, 48'000);  // it must find this rate
    bench.run(100);

    std::vector<Packet> frames, blocks;
    std::uint64_t last_time = kDate;
    for (const Packet& packet : read_file(bench.file.str())) {
        CHECK(packet.time >= last_time);
        last_time = packet.time;
        CHECK((packet.at(0) == 1 && packet.at(3) == 0));
        (packet.at(1) == 1 ? frames : blocks).push_back(packet);
    }
    CHECK(last_time <= kDate + static_cast<std::uint64_t>(bench.board.now() / kUs));
    REQUIRE((frames.size() > 480 && blocks.size() > 28));

    std::size_t place = find_frame(frames[0]);
    for (std::size_t k = 0; k < frames.size(); ++k) {
        const Packet& packet = frames[k];
        const vectors::Frame& frame = vectors::running_frames[place];
        REQUIRE(packet.bytes.size() == 4 + 4 + 4 + 16);
        CHECK((packet.at(1) == 1 && packet.at(2) == 6));
        const unsigned preamble = frame.block ? 1 : 2;
        const std::uint8_t header[] = {
            5 << 3 | 3 << 1, static_cast<std::uint8_t>(preamble << 6 | frame.bd),
            static_cast<std::uint8_t>(frame.status << 1), static_cast<std::uint8_t>(frames[0].at(7) + k)};
        CHECK(packet.has(4, header, 4));
        CHECK(same_content(packet, place));
        CHECK((packet.at(10) == 0 && packet.at(11) == 0));
        const double expected = static_cast<double>(frames[0].time) + static_cast<double>(k) * 1e6 / 48'000;
        CHECK(std::abs(static_cast<double>(packet.time) - expected) < 40);
        place = (place + 1) % kFrames;
    }

    std::size_t block = 0;
    const auto same = [&](const Packet& packet) {
        for (std::size_t k = 0; k < 16; ++k) {
            if (!packet.has(8 + 2 * k, vectors::running_frames[16 * block + k].bytes + 60, 2)) return false;
        }
        return true;
    };
    while (block < kBlocks && !same(blocks[0])) ++block;
    REQUIRE(block < kBlocks);
    for (const Packet& packet : blocks) {
        REQUIRE(packet.bytes.size() == 4 + 4 + 32);
        CHECK((packet.at(1) == 2 && packet.at(2) == 0));
        CHECK(same(packet));
        CHECK(packet.at(4) == (8 << 3 | (block == 5 ? 0 : 4) | (packet.at(4) & 3)));  // number 5 has a wrong CRC
        block = (block + 1) % kBlocks;
        const double number = static_cast<double>(&packet - blocks.data());
        const double expected = static_cast<double>(blocks[0].time) + number * 16e6 / 48'000;
        CHECK(std::abs(static_cast<double>(packet.time) - expected) < 800);  // two blocks and a read
    }

    const auto& counts = bench.sniffer.counts();
    CHECK((counts.frames == frames.size() && counts.blocks == blocks.size()));
    CHECK((counts.frames_lost == 0 && counts.blocks_lost == 0 && counts.restarts == 0));
    CHECK(bench.sniffer.nodes().nodes().size() == 4);
    CHECK_FALSE(bench.board.was_lit());
}

TEST_CASE("the times in the file also fit after lost records") {
    tools::SnifferSettings settings = packet_and_control();
    settings.rate = Rate::khz_44_1;
    settings.blocks = false;
    SnifferBench bench(settings);
    bench.board.play(vectors::running_uis, 44'100);
    bench.run(30);
    bench.board.run(65 * kMs);  // the FIFO has room for about 62 ms
    bench.run(5);

    const auto packets = read_file(bench.file.str());
    const std::size_t first = find_frame(packets.at(0));
    const std::uint64_t lost = bench.sniffer.counts().frames_lost;
    CHECK((lost > 50 && lost < 256));
    std::size_t before = 0, gaps = 0;  // records missing so far
    for (std::size_t k = 0; k < packets.size(); ++k) {
        if (!same_content(packets[k], first + k + before)) {
            REQUIRE(gaps++ == 0);
            before = lost;
            CHECK(same_content(packets[k], first + k + before));
        }
        const double expected = static_cast<double>(packets[0].time) + static_cast<double>(k + before) * 1e6 / 44'100;
        CHECK(std::abs(static_cast<double>(packets[k].time) - expected) < 60);
    }
    CHECK(gaps == 1);
}

TEST_CASE("the sniffer ends with an error if the board does") {
    SnifferBench bench({});
    bench.run(30);
    bench.board.chip.present = false;
    bench.board.chip.lose_registers();
    Error error = Error::none;
    for (int k = 0; k < 150 && error == Error::none; ++k) {
        bench.board.run(kMs);
        error = bench.sniffer.step();
    }
    CHECK((error == Error::clock_fault || error == Error::timeout));
    CHECK(read_file(bench.file.str()).empty());
}

TEST_CASE("the sniffer goes on after words that do not form records") {
    struct Noisy final : Transport {  // one word of a FIFO arrives wrong
        sim::Board board;
        bool disturb = false;
        bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) override {
            const bool good = board.transfer(out, in);
            if (disturb && out[0] == 0x40) {
                in[0] ^= 0x80;  // the length of the first record
                disturb = false;
            }
            return good;
        }
    } noisy;
    tools::SnifferSettings settings = packet_and_control();
    settings.rate = Rate::khz_48;
    std::ostringstream file;
    tools::Sniffer sniffer(noisy, file, settings,
                           [&] { return kDate + static_cast<std::uint64_t>(noisy.board.now() / kUs); });
    REQUIRE(sniffer.start() == Error::none);
    noisy.board.play(vectors::running_uis, 48'000);
    const auto run = [&](int ms) {
        for (int k = 0; k < ms; ++k) {
            noisy.board.run(kMs);
            REQUIRE(sniffer.step() == Error::none);
        }
    };
    run(40);
    const auto before = sniffer.counts();
    CHECK((before.frames > 100 && before.restarts == 0));
    noisy.disturb = true;
    run(1);
    CHECK(sniffer.counts().restarts == 1);
    run(20);
    CHECK(sniffer.counts().restarts == 1);
    CHECK(sniffer.counts().frames > before.frames + 300);
    CHECK(read_file(file.str()).size() == sniffer.counts().frames + sniffer.counts().blocks);
}
