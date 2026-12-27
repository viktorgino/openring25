// SPDX-License-Identifier: MIT
// Records a ring for Wireshark, specs/host_driver.md section 10. Linux only.
#include <getopt.h>

#include <cerrno>
#include <charconv>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <optional>
#include <string_view>
#include <thread>

#include "openring25/spidev.hpp"
#include "sniffer.hpp"

using namespace openring25;

namespace {

constexpr char kHelp[] =
    R"(Usage: or25_sniff [options] FILE

Listens to a ring and writes a pcap file for Wireshark. It never sends light.
FILE can be "-" for the standard output:  or25_sniff - | wireshark -k -i -

  -d, --device PATH   SPI device, default /dev/spidev0.0
  -s, --speed HZ      SPI clock, default 10000000, at most 12500000
  -r, --rate RATE     frame rate: 44.1, 48 or auto (default)
  -f, --frames PARTS  also record frames, with these parts: c control, s streaming, p packet.
                      With s, and often with p, the SPI port is too slow and records are missing.
  -b, --no-blocks     do not record control blocks
  -i, --ignore-crc    list nodes also from messages with a wrong CRC
  -t, --time SECONDS  stop after this time. Otherwise Ctrl+C stops.
  -h, --help          show this text
)";

struct Options {
    const char* device = "/dev/spidev0.0";
    std::uint32_t speed = 10'000'000;
    std::uint32_t seconds = 0;  // 0: no limit
    const char* file = nullptr;
    bool help = false;
    tools::SnifferSettings sniffer;
};

std::optional<std::uint32_t> number(std::string_view text, std::uint32_t most) {
    std::uint32_t value = 0;
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc() || end != text.data() + text.size() || value < 1 || value > most) return {};
    return value;
}

bool parse(Options& options, char option, std::string_view text) {
    switch (option) {
        case 'd': options.device = text.data(); return true;
        case 's': {
            const auto speed = number(text, Spidev::fastest_read);
            options.speed = speed.value_or(0);
            return speed.has_value();
        }
        case 't': {
            const auto seconds = number(text, 1'000'000);
            options.seconds = seconds.value_or(0);
            return seconds.has_value();
        }
        case 'r':
            options.sniffer.rate = text == "48" ? Rate::khz_48 : text == "44.1" ? Rate::khz_44_1 : Rate::automatic;
            return text == "48" || text == "44.1" || text == "auto";
        case 'f':
            for (const char part : text) {
                if (part == 'c') options.sniffer.frames.set(CaptureCtrl::control, true);
                else if (part == 's') options.sniffer.frames.set(CaptureCtrl::streaming, true);
                else if (part == 'p') options.sniffer.frames.set(CaptureCtrl::packet, true);
                else return false;
            }
            return !text.empty();
        case 'b': options.sniffer.blocks = false; return true;
        case 'i': options.sniffer.check_crc = false; return true;
        case 'h': options.help = true; return true;
        default: return false;
    }
}

std::optional<Options> read_options(int argc, char** argv) {
    static constexpr option kLong[] = {
        {"device", required_argument, nullptr, 'd'}, {"speed", required_argument, nullptr, 's'},
        {"rate", required_argument, nullptr, 'r'},   {"frames", required_argument, nullptr, 'f'},
        {"no-blocks", no_argument, nullptr, 'b'},    {"ignore-crc", no_argument, nullptr, 'i'},
        {"time", required_argument, nullptr, 't'},   {"help", no_argument, nullptr, 'h'},
        {nullptr, 0, nullptr, 0},
    };
    Options options;
    for (int found; (found = getopt_long(argc, argv, "d:s:r:f:bit:h", kLong, nullptr)) != -1;) {
        if (found == '?') return {};  // getopt has already said why
        if (!parse(options, static_cast<char>(found), optarg ? optarg : "")) {
            std::fprintf(stderr, "or25_sniff: wrong value '%s' for option -%c\n", optarg, found);
            return {};
        }
    }
    if (options.help) return options;
    if (optind + 1 != argc) {
        std::fputs("or25_sniff: name one FILE\n", stderr);
        return {};
    }
    options.file = argv[optind];
    return options;
}

const char* explain(Error error) {
    switch (error) {
        case Error::bus: return "the SPI transfer failed";
        case Error::wrong_device: return "no OpenRing25 board answers";
        case Error::wrong_version: return "the gateware has another register version";
        case Error::not_accepted: return "a register does not keep its value";
        case Error::clock_fault: return "the clock chip of the board does not answer";
        case Error::timeout: return "the clock of the board does not start";
        default: return "internal error";
    }
}

const char* name(State state) {
    switch (state) {
        case State::clock: return "waiting for the clock";
        case State::searching: return "no frames";
        case State::locked: return "frames, but the ring is not closed or not stable";
        case State::ring_closed: return "ring closed";
        default: return "stopped";
    }
}

void print_summary(const tools::Sniffer& sniffer) {
    const auto& counts = sniffer.counts();
    const auto& heard = sniffer.nodes().counts();
    const auto count = [](std::uint64_t value) { return static_cast<unsigned long long>(value); };
    std::fprintf(stderr, "%llu frames, %llu missing. %llu control blocks, %llu missing.\n", count(counts.frames),
                 count(counts.frames_lost), count(counts.blocks), count(counts.blocks_lost));
    std::fprintf(stderr, "%u blocks were damaged, %u others had a wrong CRC.\n", heard.damaged, heard.wrong_crc);
    if (counts.restarts) std::fprintf(stderr, "%u restarts after unreadable records.\n", counts.restarts);
    if (sniffer.nodes().nodes().empty()) return;
    std::fputs("Nodes that sent messages:\n", stderr);
    for (const HeardNode& node : sniffer.nodes().nodes()) {
        std::fprintf(stderr, "  0x%04X  %u messages", node.address, node.messages);
        if (node.position) std::fprintf(stderr, ", position %u", *node.position);
        std::fputc('\n', stderr);
    }
}

volatile std::sig_atomic_t stop_now = 0;

}  // namespace

int main(int argc, char** argv) {
    const auto options = read_options(argc, argv);
    if (!options) return 2;
    if (options->help) {
        std::fputs(kHelp, stdout);
        return 0;
    }

    Spidev spi;
    if (!spi.open(options->device, options->speed)) {
        std::fprintf(stderr, "or25_sniff: %s: %s\n", options->device, std::strerror(errno));
        return 1;
    }
    const bool to_stdout = std::string_view(options->file) == "-";
    std::ofstream file;
    if (!to_stdout) {
        file.open(options->file, std::ios::binary);
        if (!file) {
            std::fprintf(stderr, "or25_sniff: cannot write %s\n", options->file);
            return 1;
        }
    }
    std::ostream& out = to_stdout ? std::cout : file;

    // The time of day from the start on, but steps of the system clock have no effect
    using namespace std::chrono;
    const auto begin = steady_clock::now();
    const auto date = duration_cast<microseconds>(system_clock::now().time_since_epoch());
    const auto clock = [&] {
        return static_cast<std::uint64_t>((date + duration_cast<microseconds>(steady_clock::now() - begin)).count());
    };

    std::signal(SIGINT, [](int) { stop_now = 1; });
    std::signal(SIGTERM, [](int) { stop_now = 1; });
    std::signal(SIGPIPE, SIG_IGN);  // Wireshark was closed: the write fails
    tools::Sniffer sniffer(spi, out, options->sniffer, clock);
    Error error = sniffer.start();
    State shown = State::stopped;
    while (error == Error::none && out && !stop_now) {
        if (options->seconds && steady_clock::now() - begin >= seconds(options->seconds)) break;
        error = sniffer.step();
        if (error == Error::none && sniffer.report().state != shown) {
            shown = sniffer.report().state;
            std::fprintf(stderr, "%s, %s kHz\n", name(shown), sniffer.report().rate == Rate::khz_48 ? "48" : "44.1");
        }
        out.flush();
        std::this_thread::sleep_for(milliseconds(1));
    }
    if (error != Error::none) std::fprintf(stderr, "or25_sniff: %s\n", explain(error));
    if (!out) std::fputs("or25_sniff: the output cannot be written any more\n", stderr);
    print_summary(sniffer);
    return error == Error::none && out ? 0 : 1;
}
