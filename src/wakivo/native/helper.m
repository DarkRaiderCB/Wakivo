#import "common.h"
#include <sys/file.h>
#include <signal.h>
#include <time.h>
#include <stdatomic.h>
static uid_t allowed;

// Main queue owns the lease. Only the serial worker accesses settings and the journal.
static xpc_connection_t listener;
static xpc_connection_t owner;
#ifdef WAKIVO_TEST
#define TRACE(stage) fprintf(stderr, "stage %s\n", stage)
#else
#define TRACE(stage) ((void)0)
#endif
static uint64_t end, heartbeat, permitted;
static BOOL recovering, restoring, busy, stopping;
static dispatch_queue_t worker;
static atomic_bool revoked;
static uint64_t workDeadline; // worker only

static uint64_t now(void) {
    return clock_gettime_nsec_np(CLOCK_MONOTONIC);
}

#include "settings.h"
#import <CoreGraphics/CoreGraphics.h>
#import <IOKit/IOKitLib.h>

// Require positive evidence for both conditions. A daemon without access to
// display information must never infer an undocked laptop from an empty list.
static BOOL eligibleForSleep(BOOL sameUser, BOOL internalOnly, BOOL closed) {
    return sameUser && internalOnly && closed;
}

static BOOL closedUndocked(void) {
#ifdef WAKIVO_TEST
    NSDictionary *fixture = loadState(@BASE "/hardware.json");
    return eligibleForSleep([fixture[@"console"] isEqual:@"same"],
                            [fixture[@"display"] isEqual:@"internal"],
                            [fixture[@"lid"] isEqual:@"closed"]);
#elif defined(WAKIVO_LIVE_CI)
    return eligibleForSleep(NO, NO, NO);
#else
    struct stat console;
    BOOL sameUser = !stat("/dev/console", &console) && console.st_uid == allowed;
    CGDirectDisplayID displays[32];
    uint32_t count = 0;
    BOOL internalOnly = CGGetOnlineDisplayList(32, displays, &count) == kCGErrorSuccess &&
                        count == 1 && CGDisplayIsBuiltin(displays[0]);
    io_service_t root = IOServiceGetMatchingService(kIOMainPortDefault,
                                                   IOServiceMatching("IOPMrootDomain"));
    if (!root) return NO;
    CFTypeRef lid = IORegistryEntryCreateCFProperty(root, CFSTR("AppleClamshellState"),
                                                   kCFAllocatorDefault, 0);
    IOObjectRelease(root);
    BOOL closed = lid == kCFBooleanTrue;
    if (lid) CFRelease(lid);
    return eligibleForSleep(sameUser, internalOnly, closed);
#endif
}

// Only terminal recovery reaches here. The journal lock and the recovering
// gate exclude another lease until the decision and request are complete.
static BOOL sleepAfterRestore(int lock, BOOL recoveryComplete) {
    if (!closedUndocked()) return YES;
    if (!recoveryComplete) return NO;
    NSNumber *sleep = readSettings()[@"sleep"];
    if (!sleep) return NO;
    if (![sleep isEqual:@0] || !closedUndocked()) return YES;
#ifdef WAKIVO_TEST
    if (!access(BASE "/fail-sleep", F_OK)) return NO;
    TRACE("sleepnow");
#elif !defined(WAKIVO_LIVE_CI)
    if (!pmset(@[@"sleepnow"], lock)) {
        NSLog(@"Wakivo: sleep request was not confirmed");
        return NO;
    }
#endif
    return YES;
}

static BOOL approved(xpc_object_t message) {
    SecCodeRef code = NULL;
    SecStaticCodeRef binary = NULL;
    CFURLRef location = NULL;
    if (SecCodeCreateWithXPCMessage(message, 0, &code)) return NO;
    OSStatus status = SecCodeCopyStaticCode(code, 0, &binary);
    CFRelease(code);
    if (status) return NO;
    status = SecCodeCopyPath(binary, 0, &location);
    CFRelease(binary);
    if (status) return NO;
    NSURL *url = CFBridgingRelease(location);
    return [url.path isEqualToString:@CLIENT];
}

typedef void (^Reply)(int);

static void finish(Reply done) {
    atomic_store(&revoked, true);
    owner = nil;
    recovering = YES;
    if (restoring) {
        if (done) done(23);
        return;
    }
    restoring = YES;
    dispatch_async(worker, ^{
        @autoreleasepool {
            BOOL restored = transaction(0, sleepAfterRestore);
            dispatch_async(dispatch_get_main_queue(), ^{
                restoring = NO;
                recovering = !restored;
                if (done) done(restored ? 0 : 23);
                if (stopping) exit(restored ? 0 : 1);
            });
        }
    });
}

static void perform(unsigned mode, Reply done) {
    busy = YES;
    uint64_t limit = MIN(end, now() + 8 * NSEC_PER_SEC);
    dispatch_async(worker, ^{
        @autoreleasepool {
            workDeadline = limit;
            BOOL ok = applySettings(mode);
            dispatch_async(dispatch_get_main_queue(), ^{
                busy = NO;
                if (!owner) {
                    done(23); // The watchdog already scheduled restoration.
                } else if (!ok || now() >= limit) {
                    finish(^(int result) { done(23); });
                } else {
                    done(0);
                }
            });
        }
    });
}

static int handle(xpc_connection_t peer, xpc_object_t message, Reply done) {
    if (xpc_connection_get_euid(peer) != allowed || !approved(message)) return 20;
    const char *op = xpc_dictionary_get_string(message, "op");
    if (!op) return 21;
    if (!strcmp(op, "status")) return recovering ? 23 : owner ? 24 : 0;
    if (recovering) return 23;
    if (!strcmp(op, "stop")) {
        if (peer != owner) return 22;
        finish(done);
        return -1;
    }
    if (busy) return 22;
    xpc_object_t field = xpc_dictionary_get_value(message, "mode");
    if (!field || xpc_get_type(field) != XPC_TYPE_UINT64)
        return 21;
    uint64_t mode = xpc_dictionary_get_uint64(message, "mode");
    if (mode > Both) return 21;
    if (!strcmp(op, "start")) {
        if (owner) return 22;
        uint64_t seconds = xpc_dictionary_get_uint64(message, "seconds");
        permitted = xpc_dictionary_get_uint64(message, "allowed");
        if (!seconds || seconds > MaxApprovalSeconds || !permitted || permitted > Both ||
            (mode & ~permitted)) return 21;
        owner = peer;
        end = now() + seconds * NSEC_PER_SEC;
        atomic_store(&revoked, false);
    } else if (!strcmp(op, "refresh")) {
        if (peer != owner || (mode & ~permitted)) return 22;
        if (now() >= heartbeat || now() >= end) {
            finish(nil);
            return 22;
        }
    } else return 21;
    heartbeat = now() + 12 * NSEC_PER_SEC;
    perform((unsigned)mode, done);
    return -1;
}

static void acceptPeer(xpc_connection_t peer) {
    TRACE("peer");
    if (requireBuild(peer, @CLIENT)) {
        TRACE("rejected");
        xpc_connection_cancel(peer);
        return;
    }
    xpc_connection_set_target_queue(peer, dispatch_get_main_queue());
    xpc_connection_set_event_handler(peer, ^(xpc_object_t message) {
        @autoreleasepool {
            if (xpc_get_type(message) == XPC_TYPE_ERROR) {
                if (peer == owner) finish(nil);
                return;
            }
            if (xpc_get_type(message) != XPC_TYPE_DICTIONARY) return;
            TRACE("message");
            xpc_object_t reply = xpc_dictionary_create_reply(message);
            if (!reply) return;
            Reply done = ^(int result) {
                xpc_dictionary_set_int64(reply, "result", result);
                TRACE("reply");
                xpc_connection_send_message(peer, reply);
            };
            int result = handle(peer, message, done);
            if (result >= 0) done(result);
        }
    });
    xpc_connection_activate(peer);
}

int main(int argc, char **argv) {
    if (geteuid() != 0 || argc != 2) return 1;
    allowed = (uid_t)strtoul(argv[1], NULL, 10);
    if (!allowed) return 1;
    umask(077);
    @autoreleasepool {
        TRACE("starting");
        worker = dispatch_queue_create(SERVICE ".settings", DISPATCH_QUEUE_SERIAL);
        // Gate the first request on recovery, before publishing the listener.
        dispatch_sync(worker, ^{ recovering = !transaction(0, sleepAfterRestore); });
        dispatch_queue_t queue = dispatch_get_main_queue();
        listener = xpc_connection_create_mach_service(
            SERVICE, queue, XPC_CONNECTION_MACH_SERVICE_LISTENER);
        xpc_connection_set_event_handler(listener, ^(xpc_object_t peer) {
            if (xpc_get_type(peer) == XPC_TYPE_CONNECTION) acceptPeer(peer);
        });
        xpc_connection_activate(listener);
        TRACE("listening");
        static dispatch_source_t timer;
        timer = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, queue);
        dispatch_source_set_timer(timer, DISPATCH_TIME_NOW, NSEC_PER_SEC, 0);
        dispatch_source_set_event_handler(timer, ^{
            @autoreleasepool {
                if (owner && (now() >= heartbeat || now() >= end || !safeToContinue())) {
                    TRACE("watchdog");
                    finish(nil);
                } else if (recovering && !restoring) {
                    finish(nil);
                }
            }
        });
        dispatch_resume(timer);
        static dispatch_source_t stop;
        signal(SIGTERM, SIG_IGN);
        stop = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, queue);
        dispatch_source_set_event_handler(stop, ^{
            stopping = YES;
            finish(nil);
        });
        dispatch_resume(stop);
    }
    dispatch_main();
}
