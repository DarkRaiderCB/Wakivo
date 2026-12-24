#import "common.h"
#import <AppKit/AppKit.h>

// Keep in sync with HELPER_REVISION in setup.py.
enum { HelperRevision = 3 };

#ifdef DIFFERENT_BUILD
static void dropped(int signo) { _exit(14); }
#endif

#ifndef WAKIVO_TEST
static NSString *approvalDuration(unsigned seconds) {
    NSMutableArray *parts = [NSMutableArray array];
    unsigned values[] = {seconds / 3600, seconds / 60 % 60, seconds % 60};
    NSArray *units = @[@"hour", @"minute", @"second"];
    for (unsigned i = 0; i < 3; i++) {
        if (values[i]) {
            [parts addObject:[NSString stringWithFormat:@"%u %@%@", values[i], units[i],
                              values[i] == 1 ? @"" : @"s"]];
        }
    }
    return [parts componentsJoinedByString:@" "];
}

// This standalone client has no app bundle. Supply its icon before NSAlert
// initialization so AppKit need not ask IconServices to resolve the executable.
static NSAlert *sessionAlert(void) {
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
    [NSApp activateIgnoringOtherApps:YES];
    if (@available(macOS 11.0, *)) {
        NSImage *icon = [NSImage imageWithSystemSymbolName:@"cup.and.saucer"
                                 accessibilityDescription:@"Wakivo"];
        if (icon) NSApp.applicationIconImage = icon;
    }
    return [NSAlert new];
}

static BOOL confirmSession(NSAlert *alert) {
    // Hide immediately. The main run loop must still commit the window update.
    NSWindow *window = alert.window;
    window.animationBehavior = NSWindowAnimationBehaviorNone;
    NSModalResponse response = [alert runModal];
    [window orderOut:nil];
    return response == NSAlertSecondButtonReturn;
}
#endif

static int request(xpc_connection_t helper, const char *op, unsigned mode,
                   unsigned allowed, unsigned seconds) {
    xpc_object_t message = xpc_dictionary_create_empty();
    xpc_dictionary_set_string(message, "op", op);
    xpc_dictionary_set_uint64(message, "mode", mode);
    xpc_dictionary_set_uint64(message, "allowed", allowed);
    xpc_dictionary_set_uint64(message, "seconds", seconds);
#ifdef DIFFERENT_BUILD
    signal(SIGALRM, dropped);
    alarm(5);
#else
    alarm(30);
#endif
    xpc_object_t reply = xpc_connection_send_message_with_reply_sync(helper, message);
    alarm(0);
    if (xpc_get_type(reply) != XPC_TYPE_DICTIONARY) return 10;
    xpc_object_t result = xpc_dictionary_get_value(reply, "result");
    return result && xpc_get_type(result) == XPC_TYPE_INT64 ?
        (int)xpc_int64_get_value(result) : 11;
}

// A hidden NSWindow can still be visible in WindowServer until the main
// thread services its run loop. Keep all blocking XPC and stdin work serial
// on one worker. The worker owns the session and its process exit status.
static _Noreturn void runLease(unsigned mode, int (^sendRequest)(const char *, unsigned)) {
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        @autoreleasepool {
            int result = sendRequest("start", mode);
            if (result) exit(result);
            puts("ready");
            fflush(stdout);
            char line[4];
            while (fgets(line, sizeof(line), stdin)) {
                if (!strcmp(line, "x\n")) break;
                if (line[0] < '0' || line[0] > '3' || strcmp(line + 1, "\n")) exit(5);
                result = sendRequest("refresh", line[0] - '0');
                if (result) exit(result);
                puts("ready");
                fflush(stdout);
            }
            result = sendRequest("stop", 0);
            if (!result) puts("native-release");
            exit(result);
        }
    });
    // A mouse dismissal can stop the first run-loop invocation after
    // runModal returns. Only the worker owns the lifetime of the lease.
    for (;;) {
        @autoreleasepool {
            SInt32 reason = CFRunLoopRunInMode(kCFRunLoopDefaultMode, 3600, false);
            if (reason == kCFRunLoopRunFinished) exit(12); // No event sources remain.
        }
    }
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (getuid() == 0 || argc < 2) return 2;
        xpc_connection_t helper = xpc_connection_create_mach_service(
            SERVICE, NULL, XPC_CONNECTION_MACH_SERVICE_PRIVILEGED);
        if (!helper || requireBuild(helper, @SERVER)) return 3;
        xpc_connection_set_event_handler(helper, ^(xpc_object_t error) { (void)error; });
        xpc_connection_activate(helper);
        if (argc == 2 && !strcmp(argv[1], "status")) {
            int result = request(helper, "status", 0, 0, 0);
            if (result == 0 || result == 24) printf("%d %d\n", MaxApprovalSeconds, HelperRevision);
            return result;
        }
#ifdef WAKIVO_TEST
        if (argc == 2) return request(helper, argv[1], 9, 1, 1);
#endif
        if (argc != 5 || strcmp(argv[1], "lease")) return 2;
        unsigned allowed = (unsigned)atoi(argv[2]), seconds = (unsigned)atoi(argv[3]);
        unsigned mode = (unsigned)atoi(argv[4]);
        if (allowed < 1 || allowed > Both || !seconds || seconds > MaxApprovalSeconds ||
            (mode & ~allowed)) return 2;
#ifndef WAKIVO_TEST
        NSAlert *alert = sessionAlert();
        alert.messageText = @"Allow Wakivo to change system power settings?";
        NSString *scope = allowed == Both ? @"prevent system sleep and change Low Power Mode" :
            allowed == Sleep ? @"prevent system sleep" : @"change Low Power Mode";
        alert.informativeText = [NSString stringWithFormat:
            @"Wakivo can %@ for up to %@. Approval ends automatically, even without a timer.%@ "
             "Keep your Mac ventilated. If you did not start this session, cancel.",
             scope, approvalDuration(seconds),
             (allowed & Sleep) ? @" When the session ends, including after a crash, Wakivo may "
             "request sleep if the lid is closed and no external display is connected." : @""];
        [alert addButtonWithTitle:@"Cancel"];
        [alert addButtonWithTitle:@"Allow session"];
        if (!confirmSession(alert)) return 4;
#endif
        runLease(mode, ^int(const char *op, unsigned value) {
            BOOL start = !strcmp(op, "start");
            return request(helper, op, value, start ? allowed : 0, start ? seconds : 0);
        });
    }
}
