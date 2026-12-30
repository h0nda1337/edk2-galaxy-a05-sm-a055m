/* QEMU 10.0.13 TCG plugin for the single-CPU A05 test fixture.
 * Report the operands actually used by DC IVAC/CIVAC up to each DSB SY.
 * Nothing here is linked into the firmware or changes the guest's state. */
#include <glib.h>
#include <inttypes.h>
#include <string.h>
#include <qemu-plugin.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

static struct qemu_plugin_register *regs[31];
static GByteArray *value;
static uint64_t start;
static unsigned lines;
static char kind;

static void init_regs(qemu_plugin_id_t id, unsigned cpu)
{
    (void)id;
    g_assert(cpu == 0);
    g_autoptr(GArray) all = qemu_plugin_get_registers();
    for (unsigned i = 0; i < all->len; ++i) {
        qemu_plugin_reg_descriptor reg = g_array_index(all, qemu_plugin_reg_descriptor, i);
        if (reg.name[0] == 'x' && g_ascii_isdigit(reg.name[1])) {
            char *end;
            uint64_t idx = g_ascii_strtoull(reg.name + 1, &end, 10);
            if (*end == 0 && idx < G_N_ELEMENTS(regs)) {
                regs[idx] = reg.handle;
            }
        }
    }
    value = g_byte_array_sized_new(8);
}

static void finish_run(const char *end)
{
    if (lines) {
        char record[96];
        g_snprintf(record, sizeof(record), "A05-CACHE %c %" PRIx64 " %u %s\n",
                   kind, start, lines, end);
        qemu_plugin_outs(record);
        lines = 0;
    }
}

static void cache_op(unsigned cpu, void *opaque)
{
    const uint32_t insn = GPOINTER_TO_UINT(opaque);
    const unsigned idx = insn & 31;
    const char op = (insn & ~31u) == 0xd5087620 ? 'I' : 'C';
    uint64_t addr;
    g_byte_array_set_size(value, 0);
    if (cpu || idx >= G_N_ELEMENTS(regs) || !regs[idx] ||
        qemu_plugin_read_register(regs[idx], value) != 8 || value->len != 8) {
        qemu_plugin_outs("A05-CACHE error reading operand\n");
        return;
    }
    memcpy(&addr, value->data, sizeof(addr));
    addr = GUINT64_FROM_LE(addr);
    /* Early DXE can maintain unrelated ranges before a common barrier.
     * Keep every run, distinguishing a discontinuity from a real DSB. */
    if (lines && (op != kind || addr != start + (uint64_t)lines * 64)) {
        finish_run("split");
    }
    if (!lines) {
        start = addr;
        kind = op;
    }
    ++lines;
}

static void barrier(unsigned cpu, void *opaque)
{
    (void)cpu;
    (void)opaque;
    finish_run("dsb");
}

static void translate(qemu_plugin_id_t id, struct qemu_plugin_tb *tb)
{
    (void)id;
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); ++i) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint32_t code;
        if (qemu_plugin_insn_data(insn, &code, sizeof(code)) != sizeof(code)) {
            continue;
        }
        code = GUINT32_FROM_LE(code);
        if ((code & ~31u) == 0xd5087620 || (code & ~31u) == 0xd50b7e20) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, cache_op, QEMU_PLUGIN_CB_R_REGS,
                                                    GUINT_TO_POINTER(code));
        } else if (code == 0xd5033f9f) {
            qemu_plugin_register_vcpu_insn_exec_cb(insn, barrier, QEMU_PLUGIN_CB_NO_REGS, NULL);
        }
    }
}

static void release(qemu_plugin_id_t id, void *data)
{
    (void)id;
    (void)data;
    g_clear_pointer(&value, g_byte_array_unref);
}

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info,
                                          int argc, char **argv)
{
    (void)argv;
    if (argc || !info->system_emulation || strcmp(info->target_name, "aarch64") ||
        info->system.max_vcpus != 1 || info->system.smp_vcpus != 1) {
        return 1;
    }
    qemu_plugin_register_vcpu_init_cb(id, init_regs);
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate);
    qemu_plugin_register_atexit_cb(id, release, NULL);
    return 0;
}
