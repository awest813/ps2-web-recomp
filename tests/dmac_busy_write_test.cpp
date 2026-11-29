#include "dmac.hpp"
#include "hw.hpp"
#include "ipu/ipu.hpp"
#include "ps2/memory.hpp"

#include <cstdint>
#include <cstdio>
#include <cstring>

namespace {
int failures = 0;

void check(bool ok, const char *message) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        ++failures;
    }
}

void write_tag(std::uint32_t at, std::uint32_t id, std::uint16_t qwc, std::uint32_t addr) {
    const std::uint64_t tag = (static_cast<std::uint64_t>(addr) << 32) | (static_cast<std::uint64_t>(id & 7u) << 28) | qwc;
    ps2::st64(at, tag);
    ps2::st64(at + 8, 0);
}

void fill_qword(std::uint32_t at, std::uint8_t tag_byte) {
    for (std::uint32_t i = 0; i < 16; ++i) ps2::st8(at + i, static_cast<std::uint8_t>(tag_byte + i));
}

bool match_qword(const std::uint8_t *q, std::uint8_t tag_byte) {
    for (std::uint32_t i = 0; i < 16; ++i)
        if (q[i] != static_cast<std::uint8_t>(tag_byte + i)) return false;
    return true;
}

void stop_and_restart_ipu_chain() {
    ps2::hw::reset();

    // Two-tag ch4 chain mimicking Sony libmpeg: ref (4 qwords) followed by refe (3 qwords).
    constexpr std::uint32_t kChain = 0x00100000u;
    constexpr std::uint32_t kBuf0 = 0x00110000u;
    constexpr std::uint32_t kBuf1 = 0x00120000u;

    for (std::uint32_t i = 0; i < 4; ++i) fill_qword(kBuf0 + i * 16, static_cast<std::uint8_t>(0x10 + i * 16));
    for (std::uint32_t i = 0; i < 3; ++i) fill_qword(kBuf1 + i * 16, static_cast<std::uint8_t>(0x80 + i * 16));

    write_tag(kChain, 3u, 4u, kBuf0);      // ref, 4 qwords
    write_tag(kChain + 16, 0u, 3u, kBuf1); // refe, 3 qwords

    // Arm ch4 in chain mode (DIR=1, MOD=1, STR=1 -> 0x105). Note: ipu::dma_started will top up
    // the IPU FIFO on start if we don't test dmac directly, so keep the test focused by checking
    // after resetting IPU FIFO or using a chain larger than 8 qwords.
    // Let's use 12 qwords in tag 0 so 4 remain after ipu::top_up pulls 8 qwords on start!
    for (std::uint32_t i = 0; i < 12; ++i) fill_qword(kBuf0 + i * 16, static_cast<std::uint8_t>(0x10 + i));
    for (std::uint32_t i = 0; i < 3; ++i) fill_qword(kBuf1 + i * 16, static_cast<std::uint8_t>(0x90 + i));
    write_tag(kChain, 3u, 12u, kBuf0);
    write_tag(kChain + 16, 0u, 3u, kBuf1);

    ps2::dmac::write(0x1000B430u, kChain);
    ps2::dmac::write(0x1000B420u, 0u);
    ps2::dmac::write(0x1000B400u, 0x105u);

    check((ps2::dmac::read(0x1000B400u) & 0xF000010Fu) == 0x30000105u, "ch4 active in chain mode with ref tag loaded");
    check(ps2::dmac::read(0x1000B420u) == 4u, "ch4 has 4 qwords left in tag 0 after FIFO top-up");
    check(ps2::dmac::read(0x1000B410u) == kBuf0 + 8u * 16u, "ch4 MADR advanced by 8 qwords");
    check(ps2::dmac::read(0x1000B430u) == kChain + 16u, "ch4 TADR points to tag 1");

    // Writes to MADR/QWC/TADR while STR=1 must be ignored on PS2 hardware.
    ps2::dmac::write(0x1000B410u, 0x00190000u);
    ps2::dmac::write(0x1000B420u, 99u);
    ps2::dmac::write(0x1000B430u, 0x00190010u);
    check(ps2::dmac::read(0x1000B410u) == kBuf0 + 8u * 16u, "MADR write ignored while STR=1");
    check(ps2::dmac::read(0x1000B420u) == 4u, "QWC write ignored while STR=1");
    check(ps2::dmac::read(0x1000B430u) == kChain + 16u, "TADR write ignored while STR=1");

    // Writing CHCR with STR=1 while already busy must not alter MOD/TAG.
    ps2::dmac::write(0x1000B400u, 0x00000101u);
    check((ps2::dmac::read(0x1000B400u) & 0xF000010Fu) == 0x30000105u, "CHCR write with STR=1 ignored while busy");

    // sceIpuStopDMA writes 0x00000001 to D4_CHCR and then reads back D4_CHCR expecting
    // MOD=1 and TAG=0x3000 to be preserved with only STR cleared.
    ps2::dmac::write(0x1000B400u, 0x00000001u);
    const std::uint32_t saved_chcr = ps2::dmac::read(0x1000B400u);
    const std::uint32_t saved_madr = ps2::dmac::read(0x1000B410u);
    const std::uint32_t saved_qwc = ps2::dmac::read(0x1000B420u);
    const std::uint32_t saved_tadr = ps2::dmac::read(0x1000B430u);
    check(saved_chcr == 0x30000005u, "clearing STR on busy channel preserves MOD and TAG");

    // Simulate a short normal-mode side transfer (like SETIQ) while stopped.
    ps2::dmac::write(0x1000B410u, kBuf0);
    ps2::dmac::write(0x1000B420u, 1u);
    ps2::dmac::write(0x1000B400u, 0x00000101u);
    std::uint8_t q[16];
    check(ps2::dmac::ipu_pull(q), "side transfer pulls 1 qword");
    check((ps2::dmac::read(0x1000B400u) & 0x100u) == 0u, "side transfer completes and clears STR");

    // Now sceIpuRestartDMA restores MADR/TADR/QWC and writes saved_chcr | 0x100.
    // Clear the IPU input FIFO first so we pull directly via dmac::ipu_pull after restart.
    ps2::ipu::write32(0x10002010u, 0x40000000u);
    // Keep the IPU FIFO full (8 qwords) so ipu::dma_started doesn't consume our test qwords.
    const std::uint8_t dummy[16] = {};
    for (int i = 0; i < 8; ++i) ps2::ipu::write_fifo(dummy);

    ps2::dmac::write(0x1000B410u, saved_madr);
    ps2::dmac::write(0x1000B430u, saved_tadr);
    ps2::dmac::write(0x1000B420u, saved_qwc);
    ps2::dmac::write(0x1000B400u, saved_chcr | 0x100u);

    // Pull remaining 4 qwords of tag 0 + all 3 qwords of tag 1.
    for (std::uint32_t i = 8; i < 12; ++i) {
        check(ps2::dmac::ipu_pull(q), "pull remaining tag 0 qword");
        check(match_qword(q, static_cast<std::uint8_t>(0x10 + i)), "remaining tag 0 data matches");
    }
    check((ps2::dmac::read(0x1000B400u) & 0x100u) != 0u, "ch4 stays armed at end of ref tag 0");
    for (std::uint32_t i = 0; i < 3; ++i) {
        check(ps2::dmac::ipu_pull(q), "pull tag 1 qword after crossing chain boundary");
        check(match_qword(q, static_cast<std::uint8_t>(0x90 + i)), "tag 1 data matches");
    }
    check((ps2::dmac::read(0x1000B400u) & 0x100u) == 0u, "ch4 finishes after refe tag 1");
    check(!ps2::dmac::ipu_pull(q), "ch4 returns false after refe tag 1 completes");
}
}

int main() {
    stop_and_restart_ipu_chain();
    if (failures) return 1;
    std::puts("DMAC busy-channel write regression PASS");
    return 0;
}
