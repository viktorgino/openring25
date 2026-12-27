// SPDX-License-Identifier: MIT
// Registers and fields as types, made from the generated regs.h. What they mean: rdl/or25_regs.rdl.
//
//     Value<CoreCtrl> ctrl;                     // all fields at their reset values
//     ctrl.set(CoreCtrl::run, true).set(CoreCtrl::role, NodeRole::slave);
//     bool run = ctrl.get(CoreCtrl::run);       // a field of another register does not compile
#pragma once

#include <concepts>
#include <cstddef>
#include <cstdint>
#include <type_traits>

#include "openring25/regs.h"

namespace openring25 {

enum class NodeRole : std::uint8_t { off, bypass, slave, master };
enum class FrameState : std::uint8_t { unlocked, hunt, tentative_lock, locked };
enum class TxMode : std::uint8_t { dark, bypass, frames };
enum class ClockState : std::uint8_t { manual, hold, measure, fast, track };

/// Width bits of register Reg from bit Lsb on. T: bool, an unsigned number, an enum, or a signed
/// number in two's complement.
template <class Reg, unsigned Lsb, unsigned Width, class T = std::uint32_t>
struct Field {
    static constexpr std::uint32_t max = Width == 32 ? 0xFFFF'FFFF : (std::uint32_t{1} << Width) - 1;
    static constexpr std::uint32_t mask = max << Lsb;

    static constexpr std::uint32_t to_bits(T value) {
        return (static_cast<std::uint32_t>(value) & max) << Lsb;
    }
    static constexpr T from_bits(std::uint32_t word) {
        std::uint32_t bits = word >> Lsb & max;
        if constexpr (std::signed_integral<T>) {
            const std::uint32_t sign = std::uint32_t{1} << (Width - 1);
            bits = (bits ^ sign) - sign;
        }
        return static_cast<T>(bits);
    }
};

/// The 32 bits of register Reg.
template <class Reg>
class Value {
public:
    constexpr Value() : word_(Reg::reset) {}
    constexpr explicit Value(std::uint32_t word) : word_(word) {}

    template <unsigned Lsb, unsigned Width, class T>
    [[nodiscard]] constexpr T get(Field<Reg, Lsb, Width, T> field) const {
        return field.from_bits(word_);
    }
    /// Bits that do not fit are cut off. The driver checks settings before it uses them.
    template <unsigned Lsb, unsigned Width, class T>
    constexpr Value& set(Field<Reg, Lsb, Width, T> field, std::type_identity_t<T> value) {
        word_ = (word_ & ~field.mask) | field.to_bits(value);
        return *this;
    }
    [[nodiscard]] constexpr std::uint32_t word() const { return word_; }
    constexpr bool operator==(const Value&) const = default;

private:
    std::uint32_t word_;
};

// NAME: the register in regs.h. The number is that of the SPI protocol: the address divided by 4.
#define OR25_REGISTER(TYPE, NAME, RESET)                                          \
    using Self = TYPE;                                                            \
    static constexpr std::uint8_t number = offsetof(or25_regs_t, NAME) / 4;       \
    static constexpr std::uint32_t reset = RESET
#define OR25_FIELD(REG, NAME, field, ...)                                         \
    static constexpr Field<Self, OR25_REGS__##REG##__##NAME##_bp, OR25_REGS__##REG##__##NAME##_bw \
                           __VA_OPT__(, ) __VA_ARGS__> field{}
#define OR25_RESET(REG, NAME) \
    (std::uint32_t{OR25_REGS__##REG##__##NAME##_reset} << OR25_REGS__##REG##__##NAME##_bp)

struct Id {
    OR25_REGISTER(Id, ID, OR25_RESET(ID, MAGIC));
    OR25_FIELD(ID, MAGIC, magic);
};
struct Version {
    OR25_REGISTER(Version, VERSION, OR25_RESET(VERSION, MINOR) | OR25_RESET(VERSION, MAJOR));
    OR25_FIELD(VERSION, MINOR, minor_version);
    OR25_FIELD(VERSION, MAJOR, major_version);
};
struct Scratch {
    OR25_REGISTER(Scratch, SCRATCH, OR25_RESET(SCRATCH, VALUE));
    OR25_FIELD(SCRATCH, VALUE, value);
};
struct CoreCtrl {
    OR25_REGISTER(CoreCtrl, CORE_CTRL,
                  OR25_RESET(CORE_CTRL, RUN) | OR25_RESET(CORE_CTRL, ROLE) | OR25_RESET(CORE_CTRL, WAKE) |
                      OR25_RESET(CORE_CTRL, MASTER_BD) | OR25_RESET(CORE_CTRL, TEST_PATTERN));
    OR25_FIELD(CORE_CTRL, RUN, run, bool);
    OR25_FIELD(CORE_CTRL, ROLE, role, NodeRole);
    OR25_FIELD(CORE_CTRL, WAKE, wake, bool);
    OR25_FIELD(CORE_CTRL, MASTER_BD, master_bd);
    OR25_FIELD(CORE_CTRL, TEST_PATTERN, test_pattern, bool);
};
struct CoreStatus {
    OR25_REGISTER(CoreStatus, CORE_STATUS, 0);
    OR25_FIELD(CORE_STATUS, PLL_LOCKED, pll_locked, bool);
    OR25_FIELD(CORE_STATUS, LIGHT, light, bool);
    OR25_FIELD(CORE_STATUS, TX_ALLOWED, tx_allowed, bool);
    OR25_FIELD(CORE_STATUS, FRAME_STATE, frame_state, FrameState);
    OR25_FIELD(CORE_STATUS, FRAME_LOCKED, frame_locked, bool);
    OR25_FIELD(CORE_STATUS, LOCK_STABLE, lock_stable, bool);
    OR25_FIELD(CORE_STATUS, RING_CLOSED, ring_closed, bool);
    OR25_FIELD(CORE_STATUS, BLOCK_LOCKED, block_locked, bool);
    OR25_FIELD(CORE_STATUS, BD_VALID, bd_valid, bool);
    OR25_FIELD(CORE_STATUS, BD, bd);
    OR25_FIELD(CORE_STATUS, TX_MODE, tx_mode, TxMode);
    OR25_FIELD(CORE_STATUS, FORWARDING, forwarding, bool);
    OR25_FIELD(CORE_STATUS, SETTLED, settled, bool);
};
struct IrqStatus {
    OR25_REGISTER(IrqStatus, IRQ_STATUS, 0);
    OR25_FIELD(IRQ_STATUS, LOCK_GAINED, lock_gained, bool);
    OR25_FIELD(IRQ_STATUS, LOCK_LOST, lock_lost, bool);
    OR25_FIELD(IRQ_STATUS, RING_CHANGED, ring_changed, bool);
    OR25_FIELD(IRQ_STATUS, PLL_LOST, pll_lost, bool);
    OR25_FIELD(IRQ_STATUS, CAPTURE_DROPPED, capture_dropped, bool);
    OR25_FIELD(IRQ_STATUS, CONTROL_DROPPED, control_dropped, bool);
    OR25_FIELD(IRQ_STATUS, CLOCK_FAULT, clock_fault, bool);
    OR25_FIELD(IRQ_STATUS, CAPTURE_READY, capture_ready, bool);
    OR25_FIELD(IRQ_STATUS, CONTROL_READY, control_ready, bool);
    /// The bits that stay set until the host clears them
    static constexpr std::uint32_t events = OR25_REGS__IRQ_ENABLE__EVENTS_bm;
};
struct IrqEnable {
    OR25_REGISTER(IrqEnable, IRQ_ENABLE, OR25_RESET(IRQ_ENABLE, EVENTS) | OR25_RESET(IRQ_ENABLE, CONDITIONS));
    OR25_FIELD(IRQ_ENABLE, EVENTS, events);
    OR25_FIELD(IRQ_ENABLE, CONDITIONS, conditions);
};
struct CaptureCtrl {
    OR25_REGISTER(CaptureCtrl, CAPTURE_CTRL,
                  OR25_RESET(CAPTURE_CTRL, STREAMING) | OR25_RESET(CAPTURE_CTRL, PACKET) |
                      OR25_RESET(CAPTURE_CTRL, CONTROL) | OR25_RESET(CAPTURE_CTRL, THRESHOLD));
    OR25_FIELD(CAPTURE_CTRL, STREAMING, streaming, bool);
    OR25_FIELD(CAPTURE_CTRL, PACKET, packet, bool);
    OR25_FIELD(CAPTURE_CTRL, CONTROL, control, bool);
    OR25_FIELD(CAPTURE_CTRL, THRESHOLD, threshold);
};
struct CaptureLevel {
    OR25_REGISTER(CaptureLevel, CAPTURE_LEVEL, 0);
    OR25_FIELD(CAPTURE_LEVEL, WORDS, words);
};
struct CaptureData {
    OR25_REGISTER(CaptureData, CAPTURE_DATA, 0);
};
struct ControlCtrl {
    OR25_REGISTER(ControlCtrl, CONTROL_CTRL, OR25_RESET(CONTROL_CTRL, ENABLE));
    OR25_FIELD(CONTROL_CTRL, ENABLE, enable, bool);
};
struct ControlLevel {
    OR25_REGISTER(ControlLevel, CONTROL_LEVEL, 0);
    OR25_FIELD(CONTROL_LEVEL, WORDS, words);
};
struct ControlData {
    OR25_REGISTER(ControlData, CONTROL_DATA, 0);
};
struct AudioCtrl {
    OR25_REGISTER(AudioCtrl, AUDIO_CTRL,
                  OR25_RESET(AUDIO_CTRL, TDM) | OR25_RESET(AUDIO_CTRL, MCLK_512) |
                      OR25_RESET(AUDIO_CTRL, RX_LSB_FIRST) | OR25_RESET(AUDIO_CTRL, TX_LSB_FIRST) |
                      OR25_RESET(AUDIO_CTRL, TX_ENABLE));
    OR25_FIELD(AUDIO_CTRL, TDM, tdm, bool);
    OR25_FIELD(AUDIO_CTRL, MCLK_512, mclk_512, bool);
    OR25_FIELD(AUDIO_CTRL, RX_LSB_FIRST, rx_lsb_first, bool);
    OR25_FIELD(AUDIO_CTRL, TX_LSB_FIRST, tx_lsb_first, bool);
    OR25_FIELD(AUDIO_CTRL, TX_ENABLE, tx_enable, bool);
};
/// The first of two registers with one byte for each slot. slots.hpp makes them.
struct RxMap {
    OR25_REGISTER(RxMap, RX_MAP, 0);
};
struct TxMap {
    OR25_REGISTER(TxMap, TX_MAP, 0);
};
struct LinePreamble {
    OR25_REGISTER(LinePreamble, LINE_PREAMBLE,
                  OR25_RESET(LINE_PREAMBLE, BLOCK) | OR25_RESET(LINE_PREAMBLE, FRAME) |
                      OR25_RESET(LINE_PREAMBLE, ALT));
    OR25_FIELD(LINE_PREAMBLE, BLOCK, block);
    OR25_FIELD(LINE_PREAMBLE, FRAME, frame);
    OR25_FIELD(LINE_PREAMBLE, ALT, alt);
};
struct LineFormat {
    OR25_REGISTER(LineFormat, LINE_FORMAT,
                  OR25_RESET(LINE_FORMAT, MSB_FIRST) | OR25_RESET(LINE_FORMAT, PARITY_BD));
    OR25_FIELD(LINE_FORMAT, MSB_FIRST, msb_first, bool);
    OR25_FIELD(LINE_FORMAT, PARITY_BD, parity_bd, bool);
};
struct CdrLimits {
    OR25_REGISTER(CdrLimits, CDR_LIMITS, OR25_RESET(CDR_LIMITS, N_CDR) | OR25_RESET(CDR_LIMITS, N_VIOL));
    OR25_FIELD(CDR_LIMITS, N_CDR, n_cdr);
    OR25_FIELD(CDR_LIMITS, N_VIOL, n_viol);
};
struct LockLimits {
    OR25_REGISTER(LockLimits, LOCK_LIMITS,
                  OR25_RESET(LOCK_LIMITS, K_LOCK) | OR25_RESET(LOCK_LIMITS, K_LOSS) |
                      OR25_RESET(LOCK_LIMITS, K_MISS) | OR25_RESET(LOCK_LIMITS, LOS_TIMEOUT));
    OR25_FIELD(LOCK_LIMITS, K_LOCK, k_lock);
    OR25_FIELD(LOCK_LIMITS, K_LOSS, k_loss);
    OR25_FIELD(LOCK_LIMITS, K_MISS, k_miss);
    OR25_FIELD(LOCK_LIMITS, LOS_TIMEOUT, los_timeout);
};
struct StableLimit {
    OR25_REGISTER(StableLimit, STABLE_LIMIT, OR25_RESET(STABLE_LIMIT, N_STABLE));
    OR25_FIELD(STABLE_LIMIT, N_STABLE, n_stable);
};
struct CrcPoly {
    OR25_REGISTER(CrcPoly, CRC_POLY, OR25_RESET(CRC_POLY, POLY) | OR25_RESET(CRC_POLY, INIT));
    OR25_FIELD(CRC_POLY, POLY, poly);
    OR25_FIELD(CRC_POLY, INIT, init);
};
struct CrcFormat {
    OR25_REGISTER(CrcFormat, CRC_FORMAT,
                  OR25_RESET(CRC_FORMAT, XOROUT) | OR25_RESET(CRC_FORMAT, REFIN) | OR25_RESET(CRC_FORMAT, REFOUT) |
                      OR25_RESET(CRC_FORMAT, FIRST) | OR25_RESET(CRC_FORMAT, LAST));
    OR25_FIELD(CRC_FORMAT, XOROUT, xorout);
    OR25_FIELD(CRC_FORMAT, REFIN, refin, bool);
    OR25_FIELD(CRC_FORMAT, REFOUT, refout, bool);
    OR25_FIELD(CRC_FORMAT, FIRST, first);
    OR25_FIELD(CRC_FORMAT, LAST, last);
};
struct ClockCtrl {
    OR25_REGISTER(ClockCtrl, CLOCK_CTRL,
                  OR25_RESET(CLOCK_CTRL, RATE) | OR25_RESET(CLOCK_CTRL, TRACK) | OR25_RESET(CLOCK_CTRL, FAST_KP) |
                      OR25_RESET(CLOCK_CTRL, FAST_KI) | OR25_RESET(CLOCK_CTRL, NARROW_KP) |
                      OR25_RESET(CLOCK_CTRL, NARROW_KI));
    OR25_FIELD(CLOCK_CTRL, RATE, rate_48k, bool);
    OR25_FIELD(CLOCK_CTRL, TRACK, track, bool);
    OR25_FIELD(CLOCK_CTRL, FAST_KP, fast_kp);
    OR25_FIELD(CLOCK_CTRL, FAST_KI, fast_ki);
    OR25_FIELD(CLOCK_CTRL, NARROW_KP, narrow_kp);
    OR25_FIELD(CLOCK_CTRL, NARROW_KI, narrow_ki);
};
struct ClockTrim {
    OR25_REGISTER(ClockTrim, CLOCK_TRIM, OR25_RESET(CLOCK_TRIM, TRIM));
    OR25_FIELD(CLOCK_TRIM, TRIM, trim, std::int32_t);
};
struct ClockStatus {
    OR25_REGISTER(ClockStatus, CLOCK_STATUS, 0);
    OR25_FIELD(CLOCK_STATUS, TRIM, trim, std::int32_t);
    OR25_FIELD(CLOCK_STATUS, STATE, state, ClockState);
    OR25_FIELD(CLOCK_STATUS, READY, ready, bool);
};
struct PhaseLimits {
    OR25_REGISTER(PhaseLimits, PHASE_LIMITS,
                  OR25_RESET(PHASE_LIMITS, TARGET_OFFSET) | OR25_RESET(PHASE_LIMITS, SETTLE_LIMIT));
    OR25_FIELD(PHASE_LIMITS, TARGET_OFFSET, target_offset);
    OR25_FIELD(PHASE_LIMITS, SETTLE_LIMIT, settle_limit);
};
struct SettleFrames {
    OR25_REGISTER(SettleFrames, SETTLE_FRAMES, OR25_RESET(SETTLE_FRAMES, SETTLE_FRAMES));
    OR25_FIELD(SETTLE_FRAMES, SETTLE_FRAMES, settle_frames);
};
struct LockCount {
    OR25_REGISTER(LockCount, LOCK_COUNT, 0);
    OR25_FIELD(LOCK_COUNT, LOW, frame_locks_lost, std::uint16_t);
    OR25_FIELD(LOCK_COUNT, HIGH, block_locks_lost, std::uint16_t);
};
struct FrameErrors {
    OR25_REGISTER(FrameErrors, FRAME_ERRORS, 0);
    OR25_FIELD(FRAME_ERRORS, LOW, line_code, std::uint16_t);
    OR25_FIELD(FRAME_ERRORS, HIGH, parity, std::uint16_t);
};
struct BlockCount {
    OR25_REGISTER(BlockCount, BLOCK_COUNT, 0);
    OR25_FIELD(BLOCK_COUNT, LOW, blocks, std::uint16_t);
    OR25_FIELD(BLOCK_COUNT, HIGH, wrong_crc, std::uint16_t);
};

#undef OR25_REGISTER
#undef OR25_FIELD
#undef OR25_RESET

}  // namespace openring25
