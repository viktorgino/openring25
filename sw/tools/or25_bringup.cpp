// SPDX-License-Identifier: MIT
// Tests boards and rings, specs/bring_up.md. Linux only.
#include <getopt.h>

#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <deque>
#include <fstream>
#include <optional>
#include <string>
#include <string_view>
#include <thread>

#include "openring25/spidev.hpp"
#include "ring_test.hpp"

using namespace openring25;

namespace {

constexpr char kHelp[] =
    R"(Usage: or25_bringup [options] NODES

Starts the nodes of a ring, counts errors, and writes a report.

NODES, each with the SPI device of its board. At least one, and at most one master:
  -m, --master PATH      TimingMaster. Alone, with its own light sent back to it: the loop test.
  -v, --slave PATH       TimingSlave, can be given several times
  -l, --listen PATH      only listens and sends no light, can be given several times

Options:
      --only-openring25  confirms that every node on the ring is an OpenRing25 node. A master or a
                         slave needs it, because this software must not send on other rings.
  -c, --check            check only the SPI port and the clock of each board, and send no light
  -t, --time TIME        how long to measure: 90, 90s, 10m or 8h. Default 10m.
  -w, --wait TIME        how long to wait for the ring to start. Default 10s.
  -r, --rate RATE        frame rate: 44.1 or 48 (default). Listeners alone find it themselves.
  -a, --audio            send the I2S inputs over the ring, and play what comes
  -s, --speed HZ         SPI clock, default 10000000, at most 12500000
  -o, --report FILE      write the report also to this file
  -h, --help             show this text

Ctrl+C ends the measurement early. The exit code is 0 if the test has passed, 1 if not, and 2 for a
wrong command line.
)";

struct Options {
    struct Board {
        std::string path;
        Role role;
    };
    std::vector<Board> boards;
    std::optional<Rate> rate;
    std::uint32_t speed = 10'000'000;
    const char* report = nullptr;
    bool help = false;
    tools::TestSettings test;
};

constexpr int kOnlyOpenRing25 = 256;

std::optional<std::uint32_t> number(std::string_view text, std::uint32_t most) {
    std::uint32_t value = 0;
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc() || end != text.data() + text.size() || value < 1 || value > most) return {};
    return value;
}

/// In milliseconds, at most 1000 hours
std::optional<std::uint32_t> duration(std::string_view text) {
    std::uint32_t unit = 1;
    if (!text.empty() && (text.back() == 's' || text.back() == 'm' || text.back() == 'h')) {
        unit = text.back() == 'h' ? 3600 : text.back() == 'm' ? 60 : 1;
        text.remove_suffix(1);
    }
    const auto count = number(text, 3'600'000 / unit);
    if (!count) return {};
    return *count * unit * 1000;
}

bool parse(Options& options, int option, const char* text) {
    switch (option) {
        case 'm': options.boards.push_back({text, Role::master}); return true;
        case 'v': options.boards.push_back({text, Role::slave}); return true;
        case 'l': options.boards.push_back({text, Role::listener}); return true;
        case kOnlyOpenRing25: options.test.permit = TxPermit::only_openring25_nodes; return true;
        case 'c': options.test.check_only = true; return true;
        case 'a': options.test.audio = true; return true;
        case 'o': options.report = text; return true;
        case 'h': options.help = true; return true;
        case 't':
        case 'w': {
            const auto ms = duration(text);
            if (option == 't') options.test.measure_ms = ms.value_or(0);
            else options.test.wait_ms = ms.value_or(0);
            return ms.has_value();
        }
        case 'r':
            options.rate = std::string_view(text) == "48" ? Rate::khz_48 : Rate::khz_44_1;
            return std::string_view(text) == "48" || std::string_view(text) == "44.1";
        case 's': {
            const auto speed = number(text, Spidev::fastest_read);
            options.speed = speed.value_or(0);
            return speed.has_value();
        }
        default: return false;
    }
}

/// What is wrong with the options as a whole, or nothing
const char* problem(const Options& options) {
    std::size_t masters = 0, senders = 0;
    for (std::size_t k = 0; k < options.boards.size(); ++k) {
        masters += options.boards[k].role == Role::master;
        senders += options.boards[k].role != Role::listener;
        for (std::size_t other = 0; other < k; ++other) {
            if (options.boards[k].path == options.boards[other].path) return "an SPI device is named twice";
        }
    }
    if (options.boards.empty()) return "name at least one node";
    if (masters > 1) return "a ring has only one master";
    if (senders && !options.test.check_only && options.test.permit == TxPermit::none) {
        return "a master or a slave sends light, which needs --only-openring25";
    }
    return nullptr;
}

std::optional<Options> read_options(int argc, char** argv) {
    static constexpr option kLong[] = {
        {"master", required_argument, nullptr, 'm'}, {"slave", required_argument, nullptr, 'v'},
        {"listen", required_argument, nullptr, 'l'}, {"only-openring25", no_argument, nullptr, kOnlyOpenRing25},
        {"check", no_argument, nullptr, 'c'},        {"time", required_argument, nullptr, 't'},
        {"wait", required_argument, nullptr, 'w'},   {"rate", required_argument, nullptr, 'r'},
        {"audio", no_argument, nullptr, 'a'},        {"speed", required_argument, nullptr, 's'},
        {"report", required_argument, nullptr, 'o'}, {"help", no_argument, nullptr, 'h'},
        {nullptr, 0, nullptr, 0},
    };
    Options options;
    for (int found; (found = getopt_long(argc, argv, "m:v:l:ct:w:r:as:o:h", kLong, nullptr)) != -1;) {
        if (found == '?') return {};  // getopt has already said why
        if (!parse(options, found, optarg ? optarg : "")) {
            std::fprintf(stderr, "or25_bringup: wrong value '%s' for option -%c\n", optarg, found);
            return {};
        }
    }
    if (options.help) return options;
    const char* wrong = optind != argc ? "every node needs --master, --slave or --listen" : problem(options);
    if (wrong) {
        std::fprintf(stderr, "or25_bringup: %s\n", wrong);
        return {};
    }
    bool listeners_only = !options.test.check_only;
    for (const auto& board : options.boards) listeners_only = listeners_only && board.role == Role::listener;
    options.test.rate = options.rate.value_or(listeners_only ? Rate::automatic : Rate::khz_48);
    return options;
}

std::string date() {
    const std::time_t now = std::time(nullptr);
    std::array<char, 64> text{};
    std::strftime(text.data(), text.size(), "%Y-%m-%d %H:%M:%S %z", std::localtime(&now));
    return text.data();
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

    std::ofstream file;
    if (options->report) {  // at once, not after hours
        file.open(options->report);
        if (!file) {
            std::fprintf(stderr, "or25_bringup: cannot write %s\n", options->report);
            return 1;
        }
    }
    std::deque<Spidev> ports;  // cannot be moved
    std::vector<tools::TestNode> nodes;
    for (const auto& board : options->boards) {
        if (!ports.emplace_back().open(board.path.c_str(), options->speed)) {
            std::fprintf(stderr, "or25_bringup: %s: %s\n", board.path.c_str(), std::strerror(errno));
            return 1;
        }
        nodes.push_back({board.path, &ports.back(), board.role});
    }

    using namespace std::chrono;
    const std::string begin = date();
    const auto clock = [] {
        return static_cast<std::uint64_t>(duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count());
    };
    const auto tell = [](const std::string& text) { std::fprintf(stderr, "%s\n", text.c_str()); };
    for (const int signal : {SIGINT, SIGTERM, SIGHUP}) std::signal(signal, [](int) { stop_now = 1; });

    // Whatever happens, the report is written and the nodes stop sending
    tools::RingTest test(std::move(nodes), options->test, clock, tell);
    std::uint64_t next_line = 60'000;
    for (bool going = test.start(); going; going = test.step()) {
        if (stop_now) {
            test.stop();
            break;
        }
        if (test.measuring() && test.measured_ms() >= next_line) {
            next_line += 60'000;
            tell(test.progress());
        }
        std::this_thread::sleep_for(milliseconds(1));
    }

    const std::string report = test.report(begin);
    std::fputs(report.c_str(), stdout);
    if (options->report) {
        file << report << std::flush;
        if (!file) {
            std::fprintf(stderr, "or25_bringup: cannot write %s\n", options->report);
            return 1;
        }
    }
    return test.verdict() == tools::Verdict::passed ? 0 : 1;
}
