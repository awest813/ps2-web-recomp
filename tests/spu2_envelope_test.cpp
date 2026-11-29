#include "iop/iop.hpp"
#include "iop/kernel.hpp"
#include "iop/spu2.hpp"

#include <cstdint>
#include <cstdio>

namespace {

int failures = 0;

void check(bool ok, const char *message) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        ++failures;
    }
}

constexpr std::uint32_t kSpuBase = 0x1F900000u;

void write16(std::uint32_t off, std::uint16_t v) { ps2::iop::spu2::write(kSpuBase + off, v, 2); }
std::uint16_t read16(std::uint32_t off) { return static_cast<std::uint16_t>(ps2::iop::spu2::read(kSpuBase + off, 2)); }

void setup_silent_loop_block(std::uint32_t addr_words) {
    std::uint16_t *ram = ps2::iop::spu2::ram();
    ram[addr_words] = 0x0200u; // flags = 0x02 (loop), shift/filter = 0
    for (int i = 1; i < 8; ++i) ram[addr_words + i] = 0;
}

// Regression test for exponential decrease envelopes (ADSR release and decay).
// With shift >= 11 (e.g. release rate 11 -> shift 11, delta = -8), C++ truncating
// division `(delta * level) / 0x8000` rounds `-8 * 4095 / 32768` to 0, freezing
// ENVX at 4095 forever and leaking all 48 SPU2 voices in MODHSYN/NGYHSYN.
void test_exponential_release_reaches_zero() {
    ps2::iop::reset();
    setup_silent_loop_block(0x1000u);

    // Core 0, voice 0: fast linear attack (rate 0), exponential release (rate 11 -> shift 11).
    write16(0x000, 0x3FFFu); // VOLL
    write16(0x002, 0x3FFFu); // VOLR
    write16(0x004, 0x1000u); // PITCH
    write16(0x006, 0x000Fu); // ADSR1: linear attack rate 0, decay 0, SL 15
    write16(0x008, 0x002Bu); // ADSR2: exponential release (bit 5), release rate 11 (0x0B)
    write16(0x1C0, 0x0000u); // SSA hi
    write16(0x1C2, 0x1000u); // SSA lo
    write16(0x1C4, 0x0000u); // LSAX hi
    write16(0x1C6, 0x1000u); // LSAX lo

    // Key on voice 0 and advance until attack reaches full level.
    write16(0x1A0, 0x0001u);
    ps2::iop::run(256ull * 768ull * ps2::iop::kClockDivider);
    const std::uint16_t peak = read16(0x00A);
    check(peak == 0x7FFFu, "voice should reach peak ENVX after fast attack");

    // Key off voice 0 and advance ~0.6s (28800 samples).
    write16(0x1A4, 0x0001u);
    ps2::iop::run(28800ull * 768ull * ps2::iop::kClockDivider);
    const std::uint16_t after = read16(0x00A);
    if (after != 0)
        std::fprintf(stderr, "  exponential release ENVX stuck at %u (expected 0)\n", after);
    check(after == 0, "exponential release must decay all the way to ENVX == 0");
}

void test_exponential_decay_passes_4095() {
    ps2::iop::reset();
    setup_silent_loop_block(0x1000u);

    // Core 0, voice 0: fast attack, exponential decay rate 11 (shift 11), sustain level 0 (0x0800).
    write16(0x000, 0x3FFFu);
    write16(0x002, 0x3FFFu);
    write16(0x004, 0x1000u);
    write16(0x006, 0x00B0u); // ADSR1: attack 0, decay rate 11, SL 0 (target 0x0800 = 2048)
    write16(0x008, 0x1FC0u); // ADSR2: sustain rate 127 (effectively frozen once in sustain)
    write16(0x1C0, 0x0000u);
    write16(0x1C2, 0x1000u);
    write16(0x1C4, 0x0000u);
    write16(0x1C6, 0x1000u);

    write16(0x1A0, 0x0001u);
    ps2::iop::run(28800ull * 768ull * ps2::iop::kClockDivider);
    const std::uint16_t envx = read16(0x00A);
    if (envx > 0x0800u)
        std::fprintf(stderr, "  exponential decay ENVX stuck at %u (expected <= 2048)\n", envx);
    check(envx <= 0x0800u, "exponential decay must reach sustain level 0x0800 without stalling at 4095");
}

} // namespace

int main() {
    test_exponential_release_reaches_zero();
    test_exponential_decay_passes_4095();
    if (failures) {
        std::fprintf(stderr, "%d test(s) failed\n", failures);
        return 1;
    }
    std::printf("spu2_envelope_test: all checks passed\n");
    return 0;
}
