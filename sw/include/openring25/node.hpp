// SPDX-License-Identifier: MIT
// One OpenRing25 node, specs/host_driver.md sections 5 to 7.
//
//     Node node(transport);
//     Error error = node.start({.role = Role::listener, .rate = Rate::automatic}, now_ms);
//     while (error == Error::none) {
//         const auto report = node.poll(now_ms());
//         error = report.error();
//         ...
//     }
#pragma once

#include <algorithm>
#include <array>
#include <cstdint>

#include "openring25/bus.hpp"
#include "openring25/records.hpp"
#include "openring25/registers.hpp"
#include "openring25/result.hpp"
#include "openring25/slots.hpp"

namespace openring25 {

enum class Role : std::uint8_t {
    listener,  // never sends light
    bypass,
    slave,
    master,
};

enum class Rate : std::uint8_t {
    khz_44_1,
    khz_48,
    automatic,  // only for a listener
};

/// What the caller confirms about the ring. Rule 4 in specs/SOURCES.md forbids sending on a ring with
/// real MOST25 devices, because some wire values are not confirmed.
enum class TxPermit : std::uint8_t {
    none,
    only_openring25_nodes,  // every node on the ring is an OpenRing25 node
};

/// The start values are those of the gateware.
struct Settings {
    Role role = Role::listener;
    Rate rate = Rate::khz_44_1;
    TxPermit permit = TxPermit::none;
    bool wake = false;  // a slave sends although it gets no light
    bool test_pattern = false;  // a master sends it in place of the payload from the ring

    Value<CaptureCtrl> capture{};  // which parts of the frames to record
    bool control_blocks = false;
    bool tdm = false;       // 8 audio slots at the pins, not 2
    bool mclk_512 = false;  // master clock of 512 fs, not 256 fs
    bool rx_lsb_first = false, tx_lsb_first = false;
    Value<IrqEnable> interrupts{};

    std::int32_t trim = 0;  // of the clock of a master
    Value<ClockCtrl> loop{};  // gains only. The rate and track come from rate and role.
    Value<LinePreamble> preambles{};
    Value<LineFormat> line_format{};
    Value<CdrLimits> cdr{};
    Value<LockLimits> lock{};
    Value<StableLimit> stable{};
    Value<CrcPoly> crc_poly{};
    Value<CrcFormat> crc_format{};
    Value<PhaseLimits> phase{};
    Value<SettleFrames> settle{};
};

enum class State : std::uint8_t {
    stopped,
    clock,        // the clock chip is being set up
    searching,    // no frame lock
    locked,       // frame lock, but the ring is not closed or not stable yet
    ring_closed,  // normal operation
    failed,       // start again
};

/// Differences since the last report
struct Counts {
    std::uint16_t frame_locks_lost = 0, block_locks_lost = 0;
    std::uint16_t line_code_errors = 0, parity_errors = 0;
    std::uint16_t blocks = 0, wrong_crc = 0;
};

struct Report {
    State state = State::stopped;
    Rate rate = Rate::khz_44_1;  // in use, never automatic
    Value<CoreStatus> core;
    Value<ClockStatus> clock;
    Value<IrqStatus> events;  // since the last report, and the conditions now
    Counts counts;
};

class Node {
public:
    static constexpr std::uint32_t clock_limit_ms = 100;
    static constexpr std::uint32_t rate_limit_ms = 50;  // light without frame lock, for Rate::automatic
    static constexpr std::uint32_t settling_ms = 3;     // at least 2 ms, whenever the count goes up

    explicit Node(Transport& transport) : bus_(transport) {}

    /// Sets up everything anew. After an error the node is stopped.
    Error start(const Settings& settings, std::uint32_t now_ms);
    /// Leads the node on. Call it at least every 10 ms until the ring is closed.
    Result<Report> poll(std::uint32_t now_ms);
    Error stop();

    /// As a master with a stable lock: from now on send this boundary descriptor, 6 to 15. The caller
    /// must know that there is no other TimingMaster.
    Error close_ring(unsigned bd);

    /// Audio from the ring. bd: the boundary descriptor for which the slots are checked.
    Error set_rx_slots(const SlotSet& slots, unsigned bd);
    /// Audio to the ring. poll makes the change, so that no frame has samples at the old places.
    Error set_tx_slots(const SlotSet& slots, unsigned bd, std::uint32_t now_ms);
    /// The last change of the slots to the ring is complete.
    [[nodiscard]] bool tx_slots_ready() const { return tx_step_ == TxStep::none; }

    /// Read all records that are there now, and call sink(const FrameRecord&) for each.
    template <class Sink>
    Error read_frames(Sink&& sink) {
        return drain<CaptureLevel, CaptureData>(frames_, sink);
    }
    /// The same with sink(const BlockRecord&).
    template <class Sink>
    Error read_blocks(Sink&& sink) {
        return drain<ControlLevel, ControlData>(blocks_, sink);
    }

    [[nodiscard]] State state() const { return state_; }
    Bus& bus() { return bus_; }

private:
    enum class TxStep : std::uint8_t { none, turned_off, map_written };

    Error identify(const Settings& settings);
    Error write_settings(const Settings& settings);
    Error follow(const Report& report, std::uint32_t now_ms);
    Error change_tx_slots(std::uint32_t now_ms);
    Error set_run();
    void enter_clock(std::uint32_t now_ms);
    Counts count(std::array<std::uint32_t, 3> words);
    Error fail(Error error);

    template <class Level, class Data, class Reader, class Sink>
    Error drain(Reader& reader, Sink& sink) {
        const auto level = bus_.read<Level>();
        if (!level.ok()) return level.error();
        std::array<std::uint32_t, Bus::max_words> words;
        for (std::size_t left = level.value().get(Level::words); left > 0;) {
            const auto part = std::span(words).first(std::min(left, words.size()));
            if (const Error error = bus_.read_fifo(Data::number, part); error != Error::none) return error;
            for (const std::uint32_t word : part) {
                const auto record = reader.push(word);
                if (!record.ok()) return record.error();
                if (record.value()) sink(*record.value());
            }
            left -= part.size();
        }
        return Error::none;
    }

    Bus bus_;
    State state_ = State::stopped;
    Value<CoreCtrl> ctrl_;
    Value<ClockCtrl> clock_;
    Value<AudioCtrl> audio_;
    bool find_rate_ = false;
    std::uint32_t since_ms_ = 0;  // begin of the wait for the clock, or for frame lock with light
    TxStep tx_step_ = TxStep::none;
    std::uint32_t tx_since_ms_ = 0;
    std::array<std::uint32_t, 2> tx_map_{};
    std::array<std::uint32_t, 3> counters_{};
    FrameReader frames_;
    BlockReader blocks_;
};

}  // namespace openring25
