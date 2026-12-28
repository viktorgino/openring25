// SPDX-License-Identifier: MIT
#include "board.hpp"

#include <algorithm>
#include <cmath>

#include "Vor25_top.h"
#include "Vor25_top___024root.h"

// Verilator asks for it, and with MinGW there is no default. Nothing here uses its time.
double sc_time_stamp() { return 0; }

namespace sim {

namespace {
constexpr double kHostHalf = 1e12 / 24e6 / 2;
constexpr double kSckHalf = 20 * kNs;
constexpr double kLead = 100 * kNs, kTrail = 20 * kNs, kGap = 500 * kNs;
constexpr double kCrystal = 25e6;
constexpr unsigned kLockEdges = 16 * 8;  // 16 periods of clk_ref

void require(bool condition, const char* text) {
    if (!condition) throw std::logic_error(text);
}
}  // namespace

// ---- Clock chip ----

void ClockChip::lose_registers() {
    memory_ = blank();
    frequency_ = 0;
    mode_ = Mode::off;
    pull_ = false;
}

void ClockChip::lines(bool scl, bool sda_released) {
    const bool sda = sda_released && !pull_;
    if (scl && scl_ && sda != sda_) {  // start or stop condition
        bits_ = 0;
        mode_ = sda ? Mode::off : Mode::address;
        if (sda) update_frequency();
    } else if (scl && !scl_) {
        rise(sda);
    } else if (!scl && scl_) {
        fall();
    }
    scl_ = scl;
    sda_ = sda_released && !pull_;
}

void ClockChip::rise(bool sda) {
    shift_ = (shift_ << 1 | static_cast<unsigned>(sda)) & 0x1FF;
    ++bits_;
}

void ClockChip::fall() {
    if (mode_ == Mode::off || !present) {
        pull_ = false;
        return;
    }
    if (mode_ == Mode::talk) {
        if (bits_ == 9) {
            if (shift_ & 1) mode_ = Mode::off;  // the host has enough
            bits_ = 0;
        }
        pull_ = mode_ == Mode::talk && bits_ < 8 && !(out_ >> (7 - bits_) & 1);
        return;
    }
    if (bits_ == 8) {
        acknowledged_ = mode_ != Mode::address || (shift_ & 0xFE) == 0xC0;
        pull_ = acknowledged_;
    } else if (bits_ == 9) {
        bits_ = 0;
        pull_ = false;
        byte_done(static_cast<std::uint8_t>(shift_ >> 1));
    }
}

void ClockChip::byte_done(std::uint8_t byte) {
    if (!acknowledged_) {
        mode_ = Mode::off;
    } else if (mode_ == Mode::address && (byte & 1)) {
        mode_ = Mode::talk;
        out_ = pointer_ == 0 ? 0x00 : static_cast<std::uint8_t>(std::max(memory_[pointer_], 0));
        pull_ = !(out_ >> 7);
    } else if (mode_ == Mode::address) {
        mode_ = Mode::number;
    } else if (mode_ == Mode::number) {
        pointer_ = byte;
        mode_ = Mode::data;
    } else {
        memory_[pointer_++] = byte;
    }
}

double ClockChip::divider(int first) const {
    const auto reg = [&](int k) { return static_cast<unsigned>(memory_[static_cast<unsigned>(first + k)]); };
    const unsigned p1 = (reg(2) & 3) << 16 | reg(3) << 8 | reg(4);
    const unsigned p2 = (reg(5) & 15) << 16 | reg(6) << 8 | reg(7);
    const unsigned p3 = (reg(5) >> 4) << 16 | reg(0) << 8 | reg(1);
    return (p1 + 512 + static_cast<double>(p2) / p3) / 128;
}

void ClockChip::update_frequency() {
    const auto written = [&](int first) {
        return std::all_of(memory_.begin() + first, memory_.begin() + first + 8, [](int v) { return v >= 0; });
    };
    const bool on = memory_[3] >= 0 && !(memory_[3] & 1) && memory_[16] >= 0 && (memory_[16] & 0xAC) == 0x0C;
    frequency_ = on && written(26) && written(42) ? kCrystal * divider(26) / divider(42) : 0;
}

// ---- Board ----

Board::Board() : context_(std::make_unique<VerilatedContext>()), top_(std::make_unique<Vor25_top>(context_.get())) {
    top_->hspi_cs_n = 1;
    top_->fot_rx_status = 1;
    top_->i2c_scl = top_->i2c_sda = 1;
    top_->uart_rx = 1;
    top_->eval();
    run(20 * kUs);  // the reset after the configuration
}

Board::~Board() {
    dark();
    if (sink_) sink_->dark();
}

bool Board::irq() const { return !top_->hspi_irq_n; }

/// No board gets ahead of the light that it hears.
void Board::run_until(double time) {
    while (source_ && source_ != this && now_ < time) {
        const double next = std::min(time, now_ + delay_);
        source_->run_until(next - delay_);
        advance(next);
    }
    if (now_ < time) advance(time);
}

void Board::advance(double time) {
    auto& root = *top_->rootp;
    follow_chip();
    while (true) {
        const double next = std::min({host_next_, fast_next_, lock_ends_});
        if (next > time) break;
        now_ = next;
        if (next == host_next_) {
            root.or25_top__DOT__oscillator__DOT__osc = !root.or25_top__DOT__oscillator__DOT__osc;
            host_next_ += kHostHalf;
        }
        if (next == lock_ends_) {
            root.or25_top__DOT__clocks__DOT__pll__DOT__locked = 0;
            lock_ends_ = kNever;
        }
        if (next == fast_next_) fast_edge();
        evaluate();
    }
    now_ = time;
}

void Board::fast_edge() {
    auto& root = *top_->rootp;
    top_->clk_ref = edges_ % 8 < 4;
    if (edges_ >= kLockEdges) {
        root.or25_top__DOT__clocks__DOT__pll__DOT__locked = 1;
        root.or25_top__DOT__clocks__DOT__pll__DOT__clk_a = edges_ % 2 == 0;
        root.or25_top__DOT__clocks__DOT__pll__DOT__clk_b = edges_ % 4 < 2;
    }
    // Keep the phase and never fall back into the time before the lock
    edges_ = edges_ + 1 == kLockEdges + 8 ? kLockEdges : edges_ + 1;
    fast_next_ += 1e12 / chip.frequency() / 8;
    top_->fot_rx = light_level() != (now_ < wrong_until_);
    top_->i2s_sdin = microphone_;
}

/// The clocks start and stop with the chip. The PLL notices a missing reference after 1 us.
void Board::follow_chip() {
    const bool on = chip.frequency() > 0;
    if (on == clock_on_) return;
    clock_on_ = on;
    edges_ = 0;
    fast_next_ = on ? now_ : kNever;
    lock_ends_ = on ? kNever : now_ + kUs;
}

void Board::evaluate() {
    top_->fot_rx_status = !has_light();
    top_->eval();

    require(!(top_->i2c_scl__en && top_->i2c_scl__out), "i2c_scl was driven high");
    require(!(top_->i2c_sda__en && top_->i2c_sda__out), "i2c_sda was driven high");
    require(!(top_->hspi_miso__en && top_->hspi_cs_n), "hspi_miso was driven without hspi_cs_n");
    chip.lines(!top_->i2c_scl__en, !top_->i2c_sda__en);
    top_->i2c_scl = !top_->i2c_scl__en;
    top_->i2c_sda = !top_->i2c_sda__en && !chip.pulls_sda();
    follow_chip();

    if (top_->fot_tx != tx_level_) {
        tx_level_ = top_->fot_tx;
        was_lit_ = true;
        if (sink_) sink_->edges_ahead_.push_back(now_ + sink_->delay_);
    }
    if (top_->i2s_bclk != bclk_) {
        bclk_ = top_->i2s_bclk;
        if (bclk_) read_codec();
    }
}

/// I2S: slot 0 while lrclk is 0. The first bit comes one period of bclk after the change.
void Board::read_codec() {
    if (audio_bit_ >= 0) {
        audio_shift_ = audio_shift_ << 1 | top_->i2s_sdout;
        if (++audio_bit_ == 64) {
            audio_.push_back({static_cast<std::uint32_t>(audio_shift_ >> 32), static_cast<std::uint32_t>(audio_shift_)});
            audio_bit_ = -1;
        }
    }
    if (lrclk_ && !top_->i2s_lrclk) audio_bit_ = 0;
    lrclk_ = top_->i2s_lrclk;
}

// ---- Light ----

void Board::play(std::span<const std::uint64_t> uis, double frame_rate) {
    dark();
    uis_.assign(uis.begin(), uis.end());
    light_begin_ = now_;
    ui_ = 1e12 / (kFrameUis * frame_rate);
}

void Board::listen_to(Board& source, double delay) {
    dark();
    if (source.sink_) source.sink_->dark();
    source_ = &source;
    source.sink_ = this;
    delay_ = delay;
    heard_level_ = source.tx_level_;
}

void Board::dark() {
    uis_.clear();
    edges_ahead_.clear();
    if (source_) source_->sink_ = nullptr;
    source_ = nullptr;
    last_edge_ = -kMs;
}

bool Board::has_light() const { return !uis_.empty() || now_ - last_edge_ < 5 * kUs; }

bool Board::light_level() {
    if (source_) {
        while (!edges_ahead_.empty() && edges_ahead_.front() <= now_) {
            last_edge_ = edges_ahead_.front();
            heard_level_ = !heard_level_;
            edges_ahead_.pop_front();
        }
        return heard_level_;
    }
    if (uis_.empty()) return false;
    const auto count = static_cast<std::uint64_t>((now_ - light_begin_) / ui_);
    const std::uint64_t length = uis_.size() * 64;
    const std::uint64_t place = count % length;
    // Each frame begins with an edge, so every second pass is inverted if a pass ends with a 1
    const bool flip = (uis_.back() & 1) && (count / length) % 2;
    return (uis_[place / 64] >> (63 - place % 64) & 1) != flip;
}

// ---- SPI host ----

bool Board::transfer(std::span<const std::uint8_t> out, std::span<std::uint8_t> in) {
    run_until(std::max(now_, bus_free_));
    std::fill(in.begin(), in.end(), std::uint8_t{0});
    const std::size_t bits = 8 * (out.size() + in.size());
    top_->hspi_cs_n = 0;
    evaluate();
    double edge = now_ + kLead;
    for (std::size_t bit = 0; bit < bits; ++bit) {
        const std::size_t byte = bit / 8;
        const unsigned shift = 7 - bit % 8;
        top_->hspi_mosi = byte < out.size() && (out[byte] >> shift & 1);
        run_until(edge);
        if (byte >= out.size()) {
            require(top_->hspi_miso__en, "hspi_miso was not driven");
            in[byte - out.size()] |= static_cast<std::uint8_t>(top_->hspi_miso__out << shift);
        }
        top_->hspi_sck = 1;
        evaluate();
        run_until(edge + kSckHalf);
        top_->hspi_sck = 0;
        evaluate();
        edge += 2 * kSckHalf;
    }
    run_until(now_ + kTrail);
    top_->hspi_cs_n = 1;
    evaluate();
    bus_free_ = now_ + kGap;
    return true;
}

}  // namespace sim
