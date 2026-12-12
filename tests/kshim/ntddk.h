/* Minimal user-mode stand-ins so the miniport can be exercised on a host.
 * This is a test double: it proves request flow, not kernel behaviour. */
#pragma once
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include "../shim/windows.h"
typedef unsigned char UCHAR, *PUCHAR;
typedef char *PCHAR;
typedef ULONG *PULONG;
typedef BOOLEAN *PBOOLEAN;
typedef LONG NTSTATUS;
typedef UCHAR KIRQL;
typedef int KSPIN_LOCK;
typedef struct { long long QuadPart; } LARGE_INTEGER;
typedef struct _KDPC *PKDPC;
typedef VOID KDEFERRED_ROUTINE(struct _KDPC *, PVOID, PVOID, PVOID);
typedef struct _KDPC { KDEFERRED_ROUTINE *Routine; PVOID Context; } KDPC;
typedef struct { int Armed; KDPC *Dpc; } KTIMER;
typedef struct _DRIVER_OBJECT *PDRIVER_OBJECT;
typedef struct _UNICODE_STRING *PUNICODE_STRING;
#define STATUS_SUCCESS ((NTSTATUS)0)
#define STATUS_DEVICE_REMOVED ((NTSTATUS)0xC00002B6)
#define STATUS_INVALID_DEVICE_REQUEST ((NTSTATUS)0xC0000010)
#define STATUS_BUFFER_TOO_SMALL ((NTSTATUS)0xC0000023)
#define STATUS_INVALID_PARAMETER ((NTSTATUS)0xC000000D)
#define STATUS_NOT_SUPPORTED ((NTSTATUS)0xC00000BB)
#define NT_SUCCESS(s) ((s) >= 0)
#define UNREFERENCED_PARAMETER(p) (void)(p)
#define KeMemoryBarrier() MemoryBarrier()
#define C_ASSERT(e) _Static_assert(e, #e)
#define RtlCopyMemory(d, s, n) memcpy((d), (s), (n))
#define RtlZeroMemory(d, n) memset((d), 0, (n))
#define _Use_decl_annotations_
static int g_lock_depth;
static inline void KeInitializeSpinLock(KSPIN_LOCK *l) { *l = 0; }
static inline void KeAcquireSpinLock(KSPIN_LOCK *l, KIRQL *i) { assert(*l == 0); *l = 1; *i = 0; g_lock_depth++; }
static inline void KeReleaseSpinLock(KSPIN_LOCK *l, KIRQL i) { (void)i; assert(*l == 1); *l = 0; g_lock_depth--; }
static inline void KeInitializeTimer(KTIMER *t) { t->Armed = 0; t->Dpc = 0; }
static inline void KeInitializeDpc(KDPC *d, KDEFERRED_ROUTINE *r, PVOID c) { d->Routine = r; d->Context = c; }
static inline BOOLEAN KeSetTimerEx(KTIMER *t, LARGE_INTEGER due, LONG period, KDPC *d) { (void)due; (void)period; t->Armed = 1; t->Dpc = d; return 0; }
static inline BOOLEAN KeCancelTimer(KTIMER *t) { t->Armed = 0; return 1; }
static inline void KeFlushQueuedDpcs(void) {}
static inline LARGE_INTEGER KeQueryPerformanceCounter(LARGE_INTEGER *f) { LARGE_INTEGER v; (void)f; v.QuadPart = 1000; return v; }
typedef struct { struct { struct { ULONG InputBufferLength, OutputBufferLength, IoControlCode; } DeviceIoControl; } Parameters; } IO_STACK_LOCATION, *PIO_STACK_LOCATION;
typedef struct { struct { NTSTATUS Status; uintptr_t Information; } IoStatus; struct { PVOID SystemBuffer; } AssociatedIrp; IO_STACK_LOCATION Stack; } IRP, *PIRP;
#define IoGetCurrentIrpStackLocation(irp) (&(irp)->Stack)
