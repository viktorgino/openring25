// SPDX-License-Identifier: MIT
#include "openring25/node.hpp"

namespace openring25 {

namespace {
constexpr unsigned kOpenRing = 4;  // boundary descriptor of a ring that is not closed
constexpr std::int32_t kTrimLimit = 60'000;
constexpr unsigned kLastCrcByte = 25;

constexpr bool within(std::uint32_t value, std::uint32_t low, std::uint32_t high) {
    return value >= low && value <= high;
}

/// Limits from the descriptions in rdl/or25_regs.rdl
bool valid(const Settings& s) {
    const std::uint32_t n_cdr = s.cdr.get(CdrLimits::n_cdr);
    return (s.rate != Rate::automatic || s.role == Role::listener) && (!s.wake || s.role == Role::slave) &&
           (!s.test_pattern || s.role == Role::master) &&
           s.trim >= -kTrimLimit && s.trim <= kTrimLimit && s.loop.get(ClockCtrl::fast_kp) <= 8 &&
           s.loop.get(ClockCtrl::narrow_kp) <= 8 && (n_cdr == 4 || n_cdr == 8 || n_cdr == 16) &&
           within(s.cdr.get(CdrLimits::n_viol), 8, 31) && s.lock.get(LockLimits::k_lock) >= 1 &&
           s.lock.get(LockLimits::k_loss) >= 1 && s.lock.get(LockLimits::k_miss) >= 1 &&
           s.lock.get(LockLimits::los_timeout) >= 2 && s.stable.get(StableLimit::n_stable) >= 1 &&
           s.crc_format.get(CrcFormat::first) <= s.crc_format.get(CrcFormat::last) &&
           s.crc_format.get(CrcFormat::last) <= kLastCrcByte && s.phase.get(PhaseLimits::settle_limit) >= 1 &&
           s.settle.get(SettleFrames::settle_frames) >= 1;
}

constexpr NodeRole role_bits(Role role) {
    switch (role) {
        case Role::bypass: return NodeRole::bypass;
        case Role::slave: return NodeRole::slave;
        case Role::master: return NodeRole::master;
        case Role::listener: break;
    }
    return NodeRole::off;
}
}  // namespace

// ---- Start and stop ----

Error Node::start(const Settings& settings, std::uint32_t now_ms) {
    const bool sends = settings.role != Role::listener;
    if (!valid(settings)) return Error::bad_argument;
    if (sends && settings.permit != TxPermit::only_openring25_nodes) return Error::not_permitted;
    state_ = State::stopped;
    if (const Error error = identify(settings); error != Error::none) return error;

    ctrl_ = Value<CoreCtrl>().set(CoreCtrl::role, role_bits(settings.role)).set(CoreCtrl::wake, settings.wake);
    ctrl_.set(CoreCtrl::master_bd, kOpenRing).set(CoreCtrl::test_pattern, settings.test_pattern);
    clock_ = settings.loop;
    clock_.set(ClockCtrl::rate_48k, settings.rate == Rate::khz_48);
    clock_.set(ClockCtrl::track, settings.role != Role::master);
    audio_ = Value<AudioCtrl>().set(AudioCtrl::tdm, settings.tdm).set(AudioCtrl::mclk_512, settings.mclk_512);
    audio_.set(AudioCtrl::rx_lsb_first, settings.rx_lsb_first).set(AudioCtrl::tx_lsb_first, settings.tx_lsb_first);
    find_rate_ = settings.rate == Rate::automatic;
    tx_step_ = TxStep::none;
    frames_.reset(settings.capture);
    blocks_.reset();

    if (const Error error = write_settings(settings); error != Error::none) {
        (void)bus_.write(Value<CoreCtrl>());
        return error;
    }
    if (const Error error = bus_.read(LockCount::number, counters_); error != Error::none) return error;
    enter_clock(now_ms);
    return Error::none;
}

Error Node::identify(const Settings& settings) {
    const auto id = bus_.read<Id>();
    if (!id.ok()) return id.error();
    if (id.value() != Value<Id>()) return Error::wrong_device;
    const auto version = bus_.read<Version>();
    if (!version.ok()) return version.error();
    if (version.value().get(Version::major_version) != Value<Version>().get(Version::major_version)) {
        return Error::wrong_version;
    }
    if (settings.test_pattern && version.value().get(Version::minor_version) < 1) return Error::wrong_version;
    const auto status = bus_.read<CoreStatus>();
    if (!status.ok()) return status.error();
    const bool sends = settings.role != Role::listener;
    return sends && !status.value().get(CoreStatus::tx_allowed) ? Error::no_transmitter : Error::none;
}

/// With run = 0, because most of them can be written only then. Everything is read back.
Error Node::write_settings(const Settings& s) {
    struct Setting {
        std::uint8_t number;
        std::uint32_t word;
    };
    const auto setting = []<class Reg>(Value<Reg> value) { return Setting{Reg::number, value.word()}; };
    const std::array settings{
        setting(Value<CoreCtrl>()),
        setting(audio_),
        setting(s.capture),
        setting(Value<ControlCtrl>().set(ControlCtrl::enable, s.control_blocks)),
        Setting{RxMap::number, 0},
        Setting{RxMap::number + 1, 0},
        Setting{TxMap::number, 0},
        Setting{TxMap::number + 1, 0},
        setting(s.preambles),
        setting(s.line_format),
        setting(s.cdr),
        setting(s.lock),
        setting(s.stable),
        setting(s.crc_poly),
        setting(s.crc_format),
        setting(s.phase),
        setting(s.settle),
        setting(Value<ClockTrim>().set(ClockTrim::trim, s.trim)),
        setting(s.interrupts),
        // Last, and after the events are cleared: a change of the rate sets up the clock chip
        setting(clock_),
    };
    for (const Setting& each : settings) {
        if (each.number == ClockCtrl::number) {
            const Error error = bus_.write(Value<IrqStatus>(IrqStatus::events));
            if (error != Error::none) return error;
        }
        if (const Error error = bus_.write(each.number, {&each.word, 1}); error != Error::none) return error;
    }
    for (const Setting& each : settings) {
        std::uint32_t word = 0;
        if (const Error error = bus_.read(each.number, {&word, 1}); error != Error::none) return error;
        if (word != each.word) return Error::not_accepted;
    }
    return Error::none;
}

Error Node::stop() {
    state_ = State::stopped;
    ctrl_ = {};
    tx_step_ = TxStep::none;
    return bus_.write(ctrl_);
}

Error Node::fail(Error error) {
    (void)stop();
    state_ = State::failed;
    return error;
}

// ---- Operation ----

void Node::enter_clock(std::uint32_t now_ms) {
    state_ = State::clock;
    since_ms_ = now_ms;
}

Error Node::set_run() {
    ctrl_.set(CoreCtrl::run, true);
    return bus_.write(ctrl_);
}

Counts Node::count(std::array<std::uint32_t, 3> words) {
    const auto old = counters_;
    counters_ = words;
    const auto step = [&]<class Reg, unsigned Lsb, unsigned Width>(Field<Reg, Lsb, Width, std::uint16_t> field) {
        const std::size_t place = Reg::number - LockCount::number;
        return static_cast<std::uint16_t>(field.from_bits(words[place]) - field.from_bits(old[place]));
    };
    return {step(LockCount::frame_locks_lost), step(LockCount::block_locks_lost), step(FrameErrors::line_code),
            step(FrameErrors::parity),         step(BlockCount::blocks),          step(BlockCount::wrong_crc)};
}

Result<Report> Node::poll(std::uint32_t now_ms) {
    if (state_ == State::stopped || state_ == State::failed) {
        Report report;
        report.state = state_;
        return report;
    }
    Report report;
    // Status and events in one transfer, the events second. So an event comes in the same report as
    // the change of the status, or before it if it fell between the two.
    static_assert(IrqStatus::number == CoreStatus::number + 1);
    std::uint32_t clock = 0;
    std::array<std::uint32_t, 2> now{};
    std::array<std::uint32_t, 3> counters;
    Error error = bus_.read(ClockStatus::number, {&clock, 1});
    if (error == Error::none) error = bus_.read(LockCount::number, counters);
    if (error == Error::none) error = bus_.read(CoreStatus::number, now);
    const auto [core, events] = now;
    // Only those that were read are cleared
    if (error == Error::none && (events & IrqStatus::events)) {
        error = bus_.write(Value<IrqStatus>(events & IrqStatus::events));
    }
    if (error != Error::none) return fail(error);

    report.events = Value<IrqStatus>(events);
    if (report.events.get(IrqStatus::pll_lost)) {  // the FIFOs were emptied, perhaps within a record
        frames_.reset();
        blocks_.reset();
    }
    report.core = Value<CoreStatus>(core);
    report.clock = Value<ClockStatus>(clock);
    report.counts = count(counters);
    error = follow(report, now_ms);
    if (error == Error::none) error = change_tx_slots(now_ms);
    if (error != Error::none) return fail(error);
    report.state = state_;
    report.rate = clock_.get(ClockCtrl::rate_48k) ? Rate::khz_48 : Rate::khz_44_1;
    return report;
}

/// The table in specs/host_driver.md section 6
Error Node::follow(const Report& report, std::uint32_t now_ms) {
    const bool clock_works =
        report.clock.get(ClockStatus::ready) && report.core.get(CoreStatus::pll_locked);
    if (state_ == State::clock) {
        if (!clock_works) {
            if (report.events.get(IrqStatus::clock_fault)) return Error::clock_fault;
            return now_ms - since_ms_ > clock_limit_ms ? Error::timeout : Error::none;
        }
        state_ = State::searching;
        since_ms_ = now_ms;
        return ctrl_.get(CoreCtrl::run) ? Error::none : set_run();
    }
    if (!clock_works) {
        enter_clock(now_ms);
        return Error::none;
    }
    if (report.core.get(CoreStatus::frame_locked)) {
        find_rate_ = false;
        state_ = report.core.get(CoreStatus::ring_closed) ? State::ring_closed : State::locked;
        return Error::none;
    }
    if (state_ != State::searching || !report.core.get(CoreStatus::light)) since_ms_ = now_ms;
    state_ = State::searching;
    if (find_rate_ && now_ms - since_ms_ > rate_limit_ms) {
        clock_.set(ClockCtrl::rate_48k, !clock_.get(ClockCtrl::rate_48k));
        enter_clock(now_ms);
        return bus_.write(clock_);
    }
    return Error::none;
}

Error Node::close_ring(unsigned bd) {
    if (bd < lowest_valid_bd || bd > 15) return Error::bad_argument;
    if (state_ == State::stopped || state_ == State::failed || ctrl_.get(CoreCtrl::role) != NodeRole::master) {
        return Error::wrong_state;
    }
    const auto status = bus_.read<CoreStatus>();
    if (!status.ok()) return status.error();
    if (!status.value().get(CoreStatus::lock_stable)) return Error::wrong_state;
    ctrl_.set(CoreCtrl::master_bd, bd);
    return bus_.write(ctrl_);
}

// ---- Audio slots ----

Error Node::set_rx_slots(const SlotSet& slots, unsigned bd) {
    if (const Error error = check_slots(slots, bd, Direction::from_ring); error != Error::none) return error;
    if (state_ == State::stopped || state_ == State::failed) return Error::wrong_state;
    return bus_.write(RxMap::number, map_words(slots));
}

Error Node::set_tx_slots(const SlotSet& slots, unsigned bd, std::uint32_t now_ms) {
    if (const Error error = check_slots(slots, bd, Direction::to_ring); error != Error::none) return error;
    if (state_ == State::stopped || state_ == State::failed) return Error::wrong_state;
    tx_map_ = map_words(slots);
    audio_.set(AudioCtrl::tx_enable, false);
    tx_step_ = TxStep::turned_off;
    tx_since_ms_ = now_ms;
    return bus_.write(audio_);
}

Error Node::change_tx_slots(std::uint32_t now_ms) {
    if (tx_step_ == TxStep::none || now_ms - tx_since_ms_ < settling_ms) return Error::none;
    tx_since_ms_ = now_ms;
    if (tx_step_ == TxStep::turned_off) {
        tx_step_ = TxStep::map_written;
        return bus_.write(TxMap::number, tx_map_);
    }
    tx_step_ = TxStep::none;
    audio_.set(AudioCtrl::tx_enable, true);
    return bus_.write(audio_);
}

}  // namespace openring25
