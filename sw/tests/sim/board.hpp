// SPDX-License-Identifier: MIT
// The gateware on a simulated board: or25_top compiled with Verilator, and what is around its pins.
// Tests use only the pins. The two clock cells of the FPGA are stand-ins that this class drives.
#pragma once

#include <array>
#include <cstdint>
#include <deque>
#include <limits>
#include <memory>
#include <span>
#include <stdexcept>
#include <vector>

#include "openring25/transport.hpp"

class Vor25_top;
class VerilatedContext;

namespace sim {

constexpr double kNs = 1e3;  // all times are in ps
constexpr double kUs = 1e6;
constexpr double kMs = 1e9;
constexpr double kNever = std::numeric_limits<double>::infinity();
constexpr int kFrameUis = 1024;

/// The clock generator, as far as the gateware uses it: registers over I2C, and the frequency of CLK0.
class ClockChip {
public:
    bool present = true;
    double ppm = 0;  // error of the crystal

    /// Takes the levels that the gateware leaves on the lines.
    void lines(bool scl, bool sda_released);
    [[nodiscard]] bool pulls_sda() const { return pull_; }
    /// Of CLK0 in Hz, 0 while it is off. Changes at the end of a write.
    [[nodiscard]] double frequency() const { return frequency_ * (1 + ppm * 1e-6); }
    /// The supply was off for a moment.
    void lose_registers();

private:
    enum class Mode { off, address, number, data, talk };
    void rise(bool sda);
    void fall();
    void byte_done(std::uint8_t byte);
    void update_frequency();
    [[nodiscard]] double divider(int first) const;

    Mode mode_ = Mode::off;
    bool scl_ = true, sda_ = true, pull_ = false, acknowledged_ = false;
    int bits_ = 0;
    unsigned shift_ = 0;
    std::uint8_t pointer_ = 0, out_ = 0;
    std::array<int, 256> memory_ = blank();  // -1: never written
    double frequency_ = 0;

    static std::array<int, 256> blank() {
        std::array<int, 256> memory;
        memory.fill(-1);
        return memory;
    }
};

/// One node. The time runs only while a function of this class is called.
class Board final : public openring25::Transport {
public:
    ClockChip chip;

    Board();
    ~Board();
    Board(const Board&) = delete;
    Board& operator=(const Board&) = delete;

    /// SPI at the shortest times of specs/host_interface.md section 2.
    bool transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) override;

    void run(double duration) { run_until(now_ + duration); }
    void run_until(double time);
    [[nodiscard]] double now() const { return now_; }
    /// The clock of the host, which wraps around soon after the start.
    [[nodiscard]] std::uint32_t now_ms() const {
        return 0xFFFF'FFF0u + static_cast<std::uint32_t>(now_ / kMs);
    }

    /// Light at the receiver: whole frames, 16 words of 64 UIs for each, again and again.
    void play(std::span<const std::uint64_t> uis, double frame_rate);
    /// Light from another board. From now on that one runs along, at most the delay behind.
    void listen_to(Board& source, double delay);
    /// The node gets its own light back after a delay.
    void close_ring(double delay) { listen_to(*this, delay); }
    void dark();
    /// For this time the receiver gives the wrong level.
    void disturb(double duration) { wrong_until_ = now_ + duration; }

    /// fot_tx was 1 at any time.
    [[nodiscard]] bool was_lit() const { return was_lit_; }
    [[nodiscard]] bool irq() const;
    /// The level of i2s_sdin.
    void set_microphone(bool level) { microphone_ = level; }
    /// Words of slot 0 and 1 for each I2S frame since clear_audio.
    [[nodiscard]] const std::vector<std::array<std::uint32_t, 2>>& audio() const { return audio_; }
    void clear_audio() { audio_.clear(); }

private:
    void advance(double time);
    void evaluate();
    void follow_chip();
    void fast_edge();
    void read_codec();
    [[nodiscard]] bool light_level();
    [[nodiscard]] bool has_light() const;

    std::unique_ptr<VerilatedContext> context_;  // Verilator wants one for each board
    std::unique_ptr<Vor25_top> top_;
    double now_ = 0, host_next_ = kUs, fast_next_ = kNever, lock_ends_ = kNever, bus_free_ = 0;
    unsigned edges_ = 0;  // of the fast clock, since the reference started
    bool clock_on_ = false, was_lit_ = false, microphone_ = false;

    std::vector<std::uint64_t> uis_;
    double light_begin_ = 0, ui_ = 0;
    Board* source_ = nullptr;  // sends to this one
    Board* sink_ = nullptr;    // listens to this one
    double delay_ = 0;         // from the source
    std::deque<double> edges_ahead_;
    double last_edge_ = -kMs, wrong_until_ = -1;
    bool heard_level_ = false, tx_level_ = false;

    bool bclk_ = false, lrclk_ = false;
    int audio_bit_ = -1;
    std::uint64_t audio_shift_ = 0;
    std::vector<std::array<std::uint32_t, 2>> audio_;
};

}  // namespace sim
