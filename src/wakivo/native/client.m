#import "common.h"
#import <AppKit/AppKit.h>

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

static BOOL confirmSession(NSAlert *alert) {
    // The lease loop blocks on stdin. AppKit won't get another run-loop
    // turn to finish an animated dismissal until the session ends.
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

int main(int argc, char **argv) {
    @autoreleasepool {
        if (getuid() == 0 || argc < 2) return 2;
        xpc_connection_t helper = xpc_connection_create_mach_service(
            SERVICE, NULL, XPC_CONNECTION_MACH_SERVICE_PRIVILEGED);
        if (!helper || requireBuild(helper, @SERVER)) return 3;
        xpc_connection_set_event_handler(helper, ^(xpc_object_t error) { (void)error; });
        xpc_connection_activate(helper);
        if (argc == 2 && !strcmp(argv[1], "status"))
            return request(helper, "status", 0, 0, 0);
#ifdef WAKIVO_TEST
        if (argc == 2) return request(helper, argv[1], 9, 1, 1);
#endif
        if (argc != 5 || strcmp(argv[1], "lease")) return 2;
        unsigned allowed = (unsigned)atoi(argv[2]), seconds = (unsigned)atoi(argv[3]);
        unsigned mode = (unsigned)atoi(argv[4]);
        if (allowed < 1 || allowed > Both || !seconds || seconds > 14400 ||
            (mode & ~allowed)) return 2;
#ifndef WAKIVO_TEST
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        [NSApp activateIgnoringOtherApps:YES];
        NSAlert *alert = [NSAlert new];
        alert.messageText = @"Allow Wakivo to change system power settings?";
        NSString *scope = allowed == Both ? @"prevent system sleep and change Low Power Mode" :
            allowed == Sleep ? @"prevent system sleep" : @"change Low Power Mode";
        alert.informativeText = [NSString stringWithFormat:
            @"Wakivo can %@ for up to %@.%@%@ Keep your Mac ventilated. "
             "If you did not start this session, cancel.", scope, approvalDuration(seconds),
             seconds == 14400 ? @" This limit applies even without a timer. "
             "Start a new session to approve more time." : @"",
             (allowed & Sleep) ? @" When the session ends, including after a crash, Wakivo may "
             "request sleep if the lid is closed and no external display is connected." : @""];
        [alert addButtonWithTitle:@"Cancel"];
        [alert addButtonWithTitle:@"Allow session"];
        if (!confirmSession(alert)) return 4;
#endif
        int result = request(helper, "start", mode, allowed, seconds);
        if (result) return result;
        puts("ready");
        fflush(stdout);
        char line[4];
        while (fgets(line, sizeof(line), stdin)) {
            if (!strcmp(line, "x\n")) break;
            if (line[0] < '0' || line[0] > '3' || strcmp(line + 1, "\n")) return 5;
            result = request(helper, "refresh", line[0] - '0', 0, 0);
            if (result) return result;
            puts("ready");
            fflush(stdout);
        }
        result = request(helper, "stop", 0, 0, 0);
        if (!result) puts("native-release");
        return result;
    }
}
