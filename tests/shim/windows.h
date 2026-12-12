/* Linux host shim so portable JP-USD C modules can be unit tested off-Windows. */
#pragma once
#include <stdint.h>
#include <stddef.h>
typedef int32_t LONG;
typedef uint32_t ULONG;
typedef uint64_t ULONGLONG;
typedef unsigned char BOOLEAN;
typedef void VOID;
typedef void *PVOID;
#ifndef TRUE
#define TRUE 1
#define FALSE 0
#endif
#define MemoryBarrier() __sync_synchronize()
static inline LONG InterlockedCompareExchange(volatile LONG *d, LONG x, LONG c){ return __sync_val_compare_and_swap(d,c,x);}
static inline LONG InterlockedExchange(volatile LONG *d, LONG x){ return __sync_lock_test_and_set(d,x);}
#define _In_
#define _In_opt_
#define _Out_
#define _Inout_
#define _IRQL_requires_max_(x)
