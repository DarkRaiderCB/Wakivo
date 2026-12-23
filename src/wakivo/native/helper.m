#import "common.h"
#include <sys/file.h>
#include <signal.h>
#include <time.h>
static uid_t allowed;
#include "settings.h"

// All callbacks run on the main queue. One client owns a bounded lease.
static xpc_connection_t listener;
static xpc_connection_t owner;
#ifdef WAKIVO_TEST
#define TRACE(stage) fprintf(stderr, "stage %s\n", stage)
#else
#define TRACE(stage) ((void)0)
#endif
static uint64_t end, heartbeat, permitted;
static BOOL recovering;

static uint64_t now(void) {
    return clock_gettime_nsec_np(CLOCK_MONOTONIC) / NSEC_PER_SEC;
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

static BOOL finish(void) {
    owner = nil;
    recovering = !applySettings(0);
    return !recovering;
}

static int handle(xpc_connection_t peer, xpc_object_t message) {
    if (xpc_connection_get_euid(peer) != allowed || !approved(message)) return 20;
    const char *op = xpc_dictionary_get_string(message, "op");
    if (!op) return 21;
    if (!strcmp(op, "status")) return recovering ? 23 : owner ? 24 : 0;
    if (recovering) return 23;
    if (!strcmp(op, "stop")) return peer == owner ? (finish() ? 0 : 23) : 22;
    xpc_object_t field = xpc_dictionary_get_value(message, "mode");
    if (!field || xpc_get_type(field) != XPC_TYPE_UINT64)
        return 21;
    uint64_t mode = xpc_dictionary_get_uint64(message, "mode");
    if (mode > Both) return 21;
    if (!strcmp(op, "start")) {
        if (owner) return 22;
        uint64_t seconds = xpc_dictionary_get_uint64(message, "seconds");
        permitted = xpc_dictionary_get_uint64(message, "allowed");
        if (!seconds || seconds > 14400 || !permitted || permitted > Both ||
            (mode & ~permitted)) return 21;
        owner = peer;
        end = now() + seconds;
    } else if (!strcmp(op, "refresh")) {
        if (peer != owner || (mode & ~permitted)) return 22;
        if (now() >= heartbeat || now() >= end) {
            finish();
            return 22;
        }
    } else return 21;
    heartbeat = now() + 12;
    if (!applySettings(mode)) {
        finish();
        return 23;
    }
    return 0;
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
                if (peer == owner) finish();
                return;
            }
            if (xpc_get_type(message) != XPC_TYPE_DICTIONARY) return;
            TRACE("message");
            xpc_object_t reply = xpc_dictionary_create_reply(message);
            if (!reply) return;
            xpc_dictionary_set_int64(reply, "result", handle(peer, message));
            TRACE("reply");
            xpc_connection_send_message(peer, reply);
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
        finish();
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
                if (recovering || (owner && (now() >= heartbeat || now() >= end ||
                                             !safeToContinue()))) finish();
            }
        });
        dispatch_resume(timer);
        static dispatch_source_t stop;
        signal(SIGTERM, SIG_IGN);
        stop = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, queue);
        dispatch_source_set_event_handler(stop, ^{ exit(finish() ? 0 : 1); });
        dispatch_resume(stop);
    }
    dispatch_main();
}
