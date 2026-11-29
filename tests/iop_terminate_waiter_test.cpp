#include "iop/iop.hpp"
#include "iop/kernel.hpp"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

namespace {

int failures = 0;

void check(bool ok, const char *message) {
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", message);
        ++failures;
    }
}

void push_u16(std::vector<std::uint8_t> &b, std::uint16_t v) {
    b.push_back(static_cast<std::uint8_t>(v & 0xFFu));
    b.push_back(static_cast<std::uint8_t>((v >> 8) & 0xFFu));
}

void push_u32(std::vector<std::uint8_t> &b, std::uint32_t v) {
    for (int i = 0; i < 4; ++i) b.push_back(static_cast<std::uint8_t>((v >> (i * 8)) & 0xFFu));
}

struct StubSpec {
    const char *library;
    std::uint32_t index;
};

// Link a minimal synthetic IRX import table so the IOP kernel resolves each
// requested (library, index) pair to its registered HLE dispatch ID.
std::vector<std::uint32_t> resolve_hle_ids(const std::vector<StubSpec> &specs) {
    std::vector<std::uint8_t> seg;
    std::vector<std::uint32_t> stub_offsets;
    for (const StubSpec &s : specs) {
        push_u32(seg, 0x41E00000u); // import table magic
        push_u32(seg, 0u);
        push_u32(seg, 0x00000101u);
        char name[8] = {};
        std::strncpy(name, s.library, sizeof name);
        seg.insert(seg.end(), name, name + 8);
        stub_offsets.push_back(static_cast<std::uint32_t>(seg.size()));
        push_u32(seg, 0x03E00008u);           // jr $ra
        push_u32(seg, 0x24000000u | s.index); // addiu $zero, $zero, index
        push_u32(seg, 0u);
        push_u32(seg, 0u);
    }

    constexpr std::uint32_t kElfHeader = 52;
    constexpr std::uint32_t kPhdrSize = 32;
    constexpr std::uint32_t kIopmodOff = kElfHeader + 2 * kPhdrSize;
    constexpr std::uint32_t kIopmodSize = 32;
    constexpr std::uint32_t kLoadOff = kIopmodOff + kIopmodSize;

    std::vector<std::uint8_t> elf;
    elf.reserve(kLoadOff + seg.size());
    elf.insert(elf.end(), {0x7F, 'E', 'L', 'F', 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0});
    push_u16(elf, 0xFF80u); // ET_SCE_IOPRELEXEC
    push_u16(elf, 8u);      // EM_MIPS
    push_u32(elf, 1u);
    push_u32(elf, 0u);
    push_u32(elf, kElfHeader);
    push_u32(elf, 0u);
    push_u32(elf, 0u);
    push_u16(elf, kElfHeader);
    push_u16(elf, kPhdrSize);
    push_u16(elf, 2u);
    push_u16(elf, 0u);
    push_u16(elf, 0u);
    push_u16(elf, 0u);

    // PHDR 0: PT_SCE_IOPMOD
    push_u32(elf, 0x70000080u);
    push_u32(elf, kIopmodOff);
    push_u32(elf, 0u);
    push_u32(elf, 0u);
    push_u32(elf, kIopmodSize);
    push_u32(elf, 0u);
    push_u32(elf, 0u);
    push_u32(elf, 4u);

    // PHDR 1: PT_LOAD
    push_u32(elf, 1u);
    push_u32(elf, kLoadOff);
    push_u32(elf, 0u);
    push_u32(elf, 0u);
    push_u32(elf, static_cast<std::uint32_t>(seg.size()));
    push_u32(elf, static_cast<std::uint32_t>(seg.size()));
    push_u32(elf, 7u);
    push_u32(elf, 4u);

    // .iopmod header (32 bytes)
    push_u32(elf, 0xFFFFFFFFu); // moduleinfo id
    push_u32(elf, 0u);          // entry
    push_u32(elf, 0u);          // gp
    push_u32(elf, static_cast<std::uint32_t>(seg.size()));
    push_u32(elf, 0u);
    push_u32(elf, 0u);
    push_u16(elf, 0x0101u);
    const char modname[6] = "test\0";
    elf.insert(elf.end(), modname, modname + 6);

    elf.insert(elf.end(), seg.begin(), seg.end());

    const std::int32_t mod_id = ps2::iop::link_module(elf, "test.irx");
    check(mod_id > 0, "synthetic IOP test module linked");
    const std::uint32_t base = ps2::iop::kernel::modules().at(mod_id).base;

    std::vector<std::uint32_t> ids;
    ids.reserve(stub_offsets.size());
    for (std::uint32_t off : stub_offsets) {
        const std::uint32_t word = ps2::iop::ram32(base + off);
        check((word >> 26) == ps2::iop::kHleOpcode, "import stub patched to HLE opcode");
        ids.push_back(word & 0x03FFFFFFu);
    }
    return ids;
}

std::uint32_t call_direct(std::uint32_t hle_id, std::uint32_t a0 = 0, std::uint32_t a1 = 0, std::uint32_t a2 = 0, std::uint32_t a3 = 0) {
    ps2::iop::Cpu c{};
    c.r[4] = a0;
    c.r[5] = a1;
    c.r[6] = a2;
    c.r[7] = a3;
    ps2::iop::call_hle(c, hle_id);
    return c.r[2];
}

int spawn_blocking_thread(std::uint32_t hle_id, std::uint32_t a0 = 0, std::uint32_t a1 = 0) {
    const std::uint32_t entry = ps2::iop::kernel::hle_stub([hle_id, a0, a1](ps2::iop::Cpu &c) {
        c.r[4] = a0;
        c.r[5] = a1;
        ps2::iop::call_hle(c, hle_id);
    });
    const int tid = ps2::iop::kernel::create_thread(entry, 0x1000u, 16, 0, 0x02000000u, 0);
    ps2::iop::kernel::start_thread(tid, 0);
    ps2::iop::run(1024);
    return tid;
}

void run_tests() {
    ps2::iop::reset();

    enum {
        kTerminateThread,
        kReleaseWaitThread,
        kCreateSema,
        kSignalSema,
        kWaitSema,
        kPollSema,
        kReferSemaStatus,
        kCreateMbx,
        kSendMbx,
        kReceiveMbx,
        kPollMbx,
        kCreateFpl,
        kAllocateFpl,
        kPollFpl,
        kFreeFpl,
        kCreateVpl,
        kAllocateVpl,
        kPollVpl,
        kFreeVpl,
        kReferVplStatus,
    };

    const std::vector<std::uint32_t> id = resolve_hle_ids({
        {"thbase", 10},  // TerminateThread
        {"thbase", 18},  // ReleaseWaitThread
        {"thsemap", 4},  // CreateSema
        {"thsemap", 6},  // SignalSema
        {"thsemap", 8},  // WaitSema
        {"thsemap", 9},  // PollSema
        {"thsemap", 11}, // ReferSemaStatus
        {"thmsgbx", 4},  // CreateMbx
        {"thmsgbx", 6},  // SendMbx
        {"thmsgbx", 8},  // ReceiveMbx
        {"thmsgbx", 9},  // PollMbx
        {"thfpool", 4},  // CreateFpl
        {"thfpool", 6},  // AllocateFpl
        {"thfpool", 7},  // pAllocateFpl
        {"thfpool", 9},  // FreeFpl
        {"thvpool", 4},  // CreateVpl
        {"thvpool", 6},  // AllocateVpl
        {"thvpool", 7},  // pAllocateVpl
        {"thvpool", 9},  // FreeVpl
        {"thvpool", 11}, // ReferVplStatus
    });

    const std::uint32_t scratch = ps2::iop::kernel::alloc(0x400u);
    check(scratch != 0, "allocated IOP scratch buffer");

    // 1. Semaphore: reproduces the NGYSND deadlock where a stream-fill thread
    // blocks on WaitSema(mutex), gets TerminateThread'd by the stop thread, and
    // then SignalSema(mutex) must restore count to 1 rather than waking the
    // dormant thread and permanently leaking the mutex count.
    {
        ps2::iop::write32(scratch + 0, 0); // attr
        ps2::iop::write32(scratch + 4, 0); // option
        ps2::iop::write32(scratch + 8, 1); // initial count
        ps2::iop::write32(scratch + 12, 1); // max count
        const std::uint32_t sema = call_direct(id[kCreateSema], scratch);
        check(static_cast<std::int32_t>(sema) > 0, "CreateSema succeeded");
        check(call_direct(id[kPollSema], sema) == 0u, "initial PollSema acquires mutex (count 1 -> 0)");

        const int waiter = spawn_blocking_thread(id[kWaitSema], sema);
        const ps2::iop::kernel::Thread *wt = ps2::iop::kernel::thread(waiter);
        check(wt && wt->status == ps2::iop::kernel::kWait && wt->wait == ps2::iop::kernel::kWaitSema, "waiter blocked on WaitSema");

        check(call_direct(id[kTerminateThread], static_cast<std::uint32_t>(waiter)) == 0u, "TerminateThread(sema waiter) succeeded");
        check(wt->status == ps2::iop::kernel::kDormant && wt->wait == ps2::iop::kernel::kWaitNone && wt->wait_id == 0,
              "terminated sema waiter is dormant with cleared wait state");

        check(call_direct(id[kSignalSema], sema) == 0u, "SignalSema after TerminateThread succeeded");
        check(call_direct(id[kReferSemaStatus], sema, scratch + 0x40u) == 0u, "ReferSemaStatus succeeded");
        check(ps2::iop::read32(scratch + 0x40u + 16) == 1u, "sema count restored to 1 after terminating waiter");
        check(ps2::iop::read32(scratch + 0x40u + 20) == 0u, "sema waiter list empty after TerminateThread");
        check(call_direct(id[kPollSema], sema) == 0u, "subsequent PollSema succeeds without deadlocking");
    }

    // 2. Mailbox: terminating a ReceiveMbx waiter must not swallow the next SendMbx message.
    {
        ps2::iop::write32(scratch + 0, 0);
        ps2::iop::write32(scratch + 4, 0);
        const std::uint32_t mbx = call_direct(id[kCreateMbx], scratch);
        check(static_cast<std::int32_t>(mbx) > 0, "CreateMbx succeeded");

        const std::uint32_t msg_out = scratch + 0x80u;
        const int waiter = spawn_blocking_thread(id[kReceiveMbx], msg_out, mbx);
        const ps2::iop::kernel::Thread *wt = ps2::iop::kernel::thread(waiter);
        check(wt && wt->status == ps2::iop::kernel::kWait && wt->wait == ps2::iop::kernel::kWaitMbx, "waiter blocked on ReceiveMbx");

        check(call_direct(id[kTerminateThread], static_cast<std::uint32_t>(waiter)) == 0u, "TerminateThread(mbx waiter) succeeded");
        check(call_direct(id[kSendMbx], mbx, 0x12345678u) == 0u, "SendMbx after TerminateThread succeeded");

        ps2::iop::write32(msg_out, 0u);
        check(call_direct(id[kPollMbx], msg_out, mbx) == 0u, "PollMbx retrieves message instead of losing it to dormant waiter");
        check(ps2::iop::read32(msg_out) == 0x12345678u, "PollMbx message value matches");

        // Also verify ReleaseWaitThread removes the waiter from g_mbxs.
        const int waiter2 = spawn_blocking_thread(id[kReceiveMbx], msg_out, mbx);
        check(call_direct(id[kReleaseWaitThread], static_cast<std::uint32_t>(waiter2)) == 0u, "ReleaseWaitThread(mbx waiter) succeeded");
        ps2::iop::run(1024);
        check(call_direct(id[kSendMbx], mbx, 0xCAFEBABEu) == 0u, "SendMbx after ReleaseWaitThread succeeded");
        ps2::iop::write32(msg_out, 0u);
        check(call_direct(id[kPollMbx], msg_out, mbx) == 0u && ps2::iop::read32(msg_out) == 0xCAFEBABEu,
              "PollMbx retrieves message after ReleaseWaitThread");
    }

    // 3. Fixed pool: terminating an AllocateFpl waiter must return the freed block to the free list.
    {
        ps2::iop::write32(scratch + 0, 0);
        ps2::iop::write32(scratch + 4, 0);
        ps2::iop::write32(scratch + 8, 64);
        ps2::iop::write32(scratch + 12, 1);
        const std::uint32_t fpl = call_direct(id[kCreateFpl], scratch);
        check(static_cast<std::int32_t>(fpl) > 0, "CreateFpl succeeded");
        const std::uint32_t blk = call_direct(id[kPollFpl], fpl);
        check(blk != 0u, "initial pAllocateFpl took sole block");

        const int waiter = spawn_blocking_thread(id[kAllocateFpl], fpl);
        const ps2::iop::kernel::Thread *wt = ps2::iop::kernel::thread(waiter);
        check(wt && wt->status == ps2::iop::kernel::kWait && wt->wait == ps2::iop::kernel::kWaitFpl, "waiter blocked on AllocateFpl");

        check(call_direct(id[kTerminateThread], static_cast<std::uint32_t>(waiter)) == 0u, "TerminateThread(fpl waiter) succeeded");
        check(call_direct(id[kFreeFpl], fpl, blk) == 0u, "FreeFpl after TerminateThread succeeded");
        check(call_direct(id[kPollFpl], fpl) == blk, "pAllocateFpl reclaims freed block instead of leaking it to dormant waiter");
    }

    // 4. Variable pool: terminating an AllocateVpl waiter must leave VPL free space intact.
    {
        ps2::iop::write32(scratch + 0, 0);
        ps2::iop::write32(scratch + 4, 0);
        ps2::iop::write32(scratch + 8, 128);
        const std::uint32_t vpl = call_direct(id[kCreateVpl], scratch);
        check(static_cast<std::int32_t>(vpl) > 0, "CreateVpl succeeded");
        const std::uint32_t blk = call_direct(id[kPollVpl], vpl, 128);
        check(static_cast<std::int32_t>(blk) > 0, "initial pAllocateVpl took full pool");

        const int waiter = spawn_blocking_thread(id[kAllocateVpl], vpl, 128);
        const ps2::iop::kernel::Thread *wt = ps2::iop::kernel::thread(waiter);
        check(wt && wt->status == ps2::iop::kernel::kWait && wt->wait == ps2::iop::kernel::kWaitVpl, "waiter blocked on AllocateVpl");

        check(call_direct(id[kTerminateThread], static_cast<std::uint32_t>(waiter)) == 0u, "TerminateThread(vpl waiter) succeeded");
        check(call_direct(id[kFreeVpl], vpl, blk) == 0u, "FreeVpl after TerminateThread succeeded");
        check(call_direct(id[kReferVplStatus], vpl, scratch + 0xC0u) == 0u, "ReferVplStatus succeeded");
        check(ps2::iop::read32(scratch + 0xC0u + 16) == 0u, "VPL waiter count is 0 after TerminateThread");
        check(call_direct(id[kPollVpl], vpl, 128) == blk, "pAllocateVpl reclaims freed VPL memory");
    }
}

} // namespace

int main() {
    run_tests();
    if (failures) return 1;
    std::puts("IOP TerminateThread waiter-queue cleanup PASS");
    return 0;
}
