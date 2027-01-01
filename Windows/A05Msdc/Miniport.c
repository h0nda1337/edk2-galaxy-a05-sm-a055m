// StorPort virtual miniport. Bind only to the ACPI test endpoint in QEMU.
// No real MSDC address, power management or interrupts. Optional read DMA
// is confined to the separate QEMU device with a dedicated guest buffer.
#include <ntddk.h>
#include <storport.h>
#include "Msdc.h"

typedef struct {
    PUCHAR base;
    volatile LONG active;
    volatile LONG stopped;
    ULONG traceCount;
    A05_CARD card;
#ifdef A05_LAB_DMA
    A05_DMA_ARENA arena;
#endif
} ADAPTER;

#ifdef A05_LAB_DMA
#include "Cow/StorportDma.inc"
#endif

DRIVER_INITIALIZE DriverEntry;
static VIRTUAL_HW_FIND_ADAPTER findAdapter;
static HW_INITIALIZE initialize;
static HW_STARTIO startIo;
static HW_RESET_BUS resetBus;
static HW_ADAPTER_CONTROL control;
static HW_FREE_ADAPTER_RESOURCES release;

static A05_U32 readReg(void *context, A05_U32 offset)
{
    ADAPTER *a = context;
    return StorPortReadRegisterUlong(a, (PULONG)(a->base + offset));
}

static void writeReg(void *context, A05_U32 offset, A05_U32 value)
{
    ADAPTER *a = context;
    StorPortWriteRegisterUlong(a, (PULONG)(a->base + offset), value);
}

static int readTime(void *context, A05_U64 *value)
{
    LARGE_INTEGER now;
    if (StorPortQueryPerformanceCounter(context, NULL, &now) != STOR_STATUS_SUCCESS)
        return 0;
    *value = (A05_U64)now.QuadPart;
    return 1;
}

// QEMU debug mailbox. Only numeric stage, opcode, status and sense codes.
static void trace(ADAPTER *a, A05_U32 event)
{
    if (a->base && readReg(a, A05_LAB_ID) == A05_LAB_TAG) writeReg(a, 0xd8, event);
}

static void release(PVOID extension)
{
    ADAPTER *a = extension;
    InterlockedExchange(&a->stopped, 1);
#ifdef A05_LAB_DMA
    if (!a->active) freeArena(a);
#endif
    if (a->base) {
        StorPortFreeDeviceBase(a, a->base);
        a->base = NULL;
    }
}

static ULONG findAdapter(PVOID extension, PVOID context, PVOID bus, PVOID lower,
                         PCHAR args, PPORT_CONFIGURATION_INFORMATION cfg, PBOOLEAN again)
{
    ADAPTER *a = extension;
    UNREFERENCED_PARAMETER(context);
    UNREFERENCED_PARAMETER(bus);
    UNREFERENCED_PARAMETER(lower);
    UNREFERENCED_PARAMETER(args);
    if (again) *again = FALSE;
    if (!cfg || cfg->Length < sizeof(*cfg) || cfg->DumpMode ||
        cfg->NumberOfAccessRanges != 1 || !cfg->AccessRanges) return SP_RETURN_BAD_CONFIG;
    PACCESS_RANGE r = &(*cfg->AccessRanges)[0];
    if (!r->RangeInMemory || r->RangeStart.QuadPart != A05_LAB_BASE ||
        r->RangeLength != A05_LAB_SIZE) return SP_RETURN_NOT_FOUND;
    a->base = StorPortGetDeviceBase(a, cfg->AdapterInterfaceType, cfg->SystemIoBusNumber,
                                    r->RangeStart, r->RangeLength, FALSE);
    if (!a->base) return SP_RETURN_ERROR;
    if (readReg(a, A05_LAB_ID) != A05_LAB_TAG) {
        release(a);
        return SP_RETURN_NOT_FOUND;
    }
#ifdef A05_LAB_DMA
    if (!mapArena(a)) {
        trace(a, 0x01000001);
        release(a);
        return SP_RETURN_ERROR;
    }
#endif
    trace(a, 0x01000000);
    cfg->VirtualDevice = TRUE;
    cfg->NumberOfBuses = 1;
    cfg->InitiatorBusId[0] = 7;
    cfg->MaximumNumberOfTargets = 1;
    cfg->MaximumNumberOfLogicalUnits = 1;
    cfg->MaximumTransferLength = A05_MAX_BYTES;
    cfg->NumberOfPhysicalBreaks = A05_MAX_BYTES / PAGE_SIZE + 1;
    cfg->MaxNumberOfIO = 1;
    cfg->MaxIOsPerLun = 1;
    cfg->AlignmentMask = 0;
    cfg->MapBuffers = STOR_MAP_ALL_BUFFERS_INCLUDING_READ_WRITE;
    // Leave StorPort's transport capability defaults intact. The queue limit,
    // not a change to the port's bus-master or tagged-queue flags, sets QD1.
    cfg->InitialLunQueueDepth = 1;
    cfg->SynchronizationModel = StorSynchronizeFullDuplex;
    cfg->SrbType = SRB_TYPE_SCSI_REQUEST_BLOCK;
    return SP_RETURN_FOUND;
}

static BOOLEAN initialize(PVOID extension)
{
    ADAPTER *a = extension;
    LARGE_INTEGER freq, now;
    if (!a->base) return FALSE;
    trace(a, 0x02000000);
    if (StorPortQueryPerformanceCounter(a, &freq, &now) != STOR_STATUS_SUCCESS ||
        freq.QuadPart <= 0) return FALSE;
    a->card.context = a;
    a->card.read = readReg;
    a->card.write = writeReg;
    a->card.time = readTime;
    a->card.frequency = (A05_U64)freq.QuadPart;
    enum A05_ERROR error = A05Open(&a->card);
    trace(a, 0x03000000U | error);
    return error == A05_OK;
}

static void completeScsi(ADAPTER *a, PSCSI_REQUEST_BLOCK request)
{
    ULONG bytes = request->DataTransferLength;
    PVOID address = NULL;
    int dataIn = (request->SrbFlags & SRB_FLAGS_UNSPECIFIED_DIRECTION) == SRB_FLAGS_DATA_IN;
    request->DataTransferLength = 0;
    if (request->PathId || request->TargetId || request->Lun) {
        request->SrbStatus = SRB_STATUS_NO_DEVICE;
        return;
    }
    if (!request->CdbLength || request->CdbLength > sizeof(request->Cdb) || bytes > A05_MAX_BYTES) {
        request->SrbStatus = SRB_STATUS_INVALID_REQUEST;
        return;
    }
#ifdef A05_LAB_COW
    if (bytes && (dataIn ||
                  (request->SrbFlags & SRB_FLAGS_UNSPECIFIED_DIRECTION) == SRB_FLAGS_DATA_OUT)) {
#else
    if (bytes && dataIn) {
#endif
        // StorPort mapped all data buffers for this adapter, including reads.
        address = request->DataBuffer;
        if (!address) {
            request->SrbStatus = SRB_STATUS_ERROR;
            return;
        }
    }
    A05_RESULT r = A05Scsi(&a->card, request->Cdb, request->CdbLength,
                           dataIn, address, bytes);
    request->DataTransferLength = r.bytes;
    if (!r.key) {
        request->SrbStatus = r.bytes < bytes ? SRB_STATUS_DATA_OVERRUN : SRB_STATUS_SUCCESS;
        return;
    }
    request->SrbStatus = SRB_STATUS_ERROR;
    request->ScsiStatus = SCSISTAT_CHECK_CONDITION;
    if (request->SenseInfoBuffer && request->SenseInfoBufferLength >= 18 &&
        !(request->SrbFlags & SRB_FLAGS_DISABLE_AUTOSENSE)) {
        PUCHAR sense = request->SenseInfoBuffer;
        RtlZeroMemory(sense, 18);
        sense[0] = 0x70;
        sense[2] = r.key;
        sense[7] = 10;
        sense[12] = r.asc;
        sense[13] = r.ascq;
        request->SenseInfoBufferLength = 18;
        request->SrbStatus |= SRB_STATUS_AUTOSENSE_VALID;
    }
}

static BOOLEAN startIo(PVOID extension, PSCSI_REQUEST_BLOCK request)
{
    ADAPTER *a = extension;
    request->ScsiStatus = SCSISTAT_GOOD;
    if (InterlockedCompareExchange(&a->active, 1, 0) != 0) {
        request->DataTransferLength = 0;
        request->SrbStatus = SRB_STATUS_BUSY;
    } else {
        UCHAR opcode = request->Function;
        if (a->stopped || !a->base) {
            request->DataTransferLength = 0;
            request->SrbStatus = SRB_STATUS_NO_DEVICE;
        } else if (request->Function == SRB_FUNCTION_EXECUTE_SCSI &&
                   request->Length >= sizeof(SCSI_REQUEST_BLOCK)) {
            opcode = request->Cdb[0];
            completeScsi(a, request);
        } else {
            request->DataTransferLength = 0;
            switch (request->Function) {
            case SRB_FUNCTION_FLUSH:
            case SRB_FUNCTION_SHUTDOWN:
#ifdef A05_LAB_COW
                request->SrbStatus = A05Flush(&a->card) ? SRB_STATUS_ERROR : SRB_STATUS_SUCCESS;
                break;
#endif
            case SRB_FUNCTION_RESET_DEVICE:
            case SRB_FUNCTION_RESET_LOGICAL_UNIT:
                request->SrbStatus = a->card.fault ? SRB_STATUS_ERROR : SRB_STATUS_SUCCESS;
                break;
            default:
                request->SrbStatus = SRB_STATUS_INVALID_REQUEST;
                break;
            }
        }
#ifdef A05_LAB_COW
        if (!a->stopped && (a->traceCount < 128 || !(a->traceCount % 1024) || a->card.fault)) {
            trace(a, 0x04000000U | ((A05_U32)opcode << 16) |
                  ((A05_U32)request->SrbStatus << 8) | a->card.fault);
        }
        ++a->traceCount;
#else
        if (!a->stopped && (a->traceCount < 128 || a->card.fault)) {
            trace(a, 0x04000000U | ((A05_U32)opcode << 16) |
                  ((A05_U32)request->SrbStatus << 8) | a->card.fault);
            ++a->traceCount;
        }
#endif
        InterlockedExchange(&a->active, 0);
    }
    StorPortNotification(RequestComplete, a, request);
    return TRUE;
}

static BOOLEAN resetBus(PVOID extension, ULONG path)
{
    ADAPTER *a = extension;
    // No outstanding asynchronous IO. Never reset the underlying eMMC or
    // turn a failed transfer into a successful reset.
    return !path && !a->active && !a->stopped && a->card.ready && !a->card.fault;
}

static SCSI_ADAPTER_CONTROL_STATUS control(PVOID extension, SCSI_ADAPTER_CONTROL_TYPE type,
                                            PVOID parameters)
{
    ADAPTER *a = extension;
    if (type == ScsiQuerySupportedControlTypes) {
        PSCSI_SUPPORTED_CONTROL_TYPE_LIST list = parameters;
        if (!list) return ScsiAdapterControlUnsuccessful;
        if (list->MaxControlType > ScsiStopAdapter)
            list->SupportedTypeList[ScsiStopAdapter] = TRUE;
        if (list->MaxControlType > ScsiRestartAdapter)
            list->SupportedTypeList[ScsiRestartAdapter] = TRUE;
    } else if (type == ScsiStopAdapter) {
        InterlockedExchange(&a->stopped, 1);
    } else if (type == ScsiRestartAdapter && !a->active && a->base &&
               a->card.ready && !a->card.fault && readReg(a, A05_LAB_ID) == A05_LAB_TAG) {
        InterlockedExchange(&a->stopped, 0);
    } else {
        return ScsiAdapterControlUnsuccessful;
    }
    return ScsiAdapterControlSuccess;
}

NTSTATUS DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING path)
{
    HW_INITIALIZATION_DATA h = {0};
    h.HwInitializationDataSize = sizeof(h);
    h.AdapterInterfaceType = Internal;
    h.FeatureSupport = STOR_FEATURE_VIRTUAL_MINIPORT | STOR_FEATURE_SET_ADAPTER_INTERFACE_TYPE |
                       STOR_FEATURE_ADAPTER_NOT_REQUIRE_IO_PORT;
    h.DeviceExtensionSize = sizeof(ADAPTER);
    h.NumberOfAccessRanges = 1;
    h.HwInitialize = initialize;
    h.HwFindAdapter = (PVOID)findAdapter;
    h.HwFreeAdapterResources = release;
    h.HwStartIo = startIo;
    h.HwResetBus = resetBus;
    h.HwAdapterControl = control;
    h.MapBuffers = STOR_MAP_ALL_BUFFERS_INCLUDING_READ_WRITE;
    h.AutoRequestSense = TRUE;
    h.TaggedQueuing = TRUE;
    h.MultipleRequestPerLu = TRUE;
    h.SrbTypeFlags = SRB_TYPE_FLAG_SCSI_REQUEST_BLOCK;
    return (NTSTATUS)StorPortInitialize(driver, path, &h, NULL);
}
