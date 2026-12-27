// SPDX-License-Identifier: MIT
// A node on the simulated board, and what most tests do with it.
#pragma once

#include <catch2/catch_test_macros.hpp>
#include <catch2/generators/catch_generators.hpp>

#include "board.hpp"
#include "openring25/node.hpp"
#include "vectors.hpp"

struct Bench {
    sim::Board board;
    openring25::Node node{board};
    openring25::Report report;

    const openring25::Report& poll() {
        const auto result = node.poll(board.now_ms());
        REQUIRE(result.error() == openring25::Error::none);
        return report = result.value();
    }
    void wait(int ms) {
        for (int k = 0; k < ms; ++k) {
            board.run(sim::kMs);
            poll();
        }
    }
    const openring25::Report& until(openring25::State state, int limit_ms) {
        for (int k = 0; k < limit_ms * 4; ++k) {
            if (poll().state == state) return report;
            board.run(sim::kMs / 4);
        }
        FAIL("state " << int(report.state) << " after " << limit_ms << " ms, status " << std::hex
                      << report.core.word() << ", clock " << report.clock.word());
        return report;
    }
    void play(std::span<const std::uint64_t> uis, double frame_rate) { board.play(uis, frame_rate); }
};

/// The lock counts as stable after 64 frames instead of 4096, to keep the tests short.
inline openring25::Settings listener(openring25::Rate rate) {
    openring25::Settings settings;
    settings.rate = rate;
    settings.stable.set(openring25::StableLimit::n_stable, 64);
    return settings;
}
