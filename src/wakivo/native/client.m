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

// NSAlert synchronously resolves an app icon for this bundle-less executable.
// Use a text-only panel so icon lookup cannot consume the approval deadline.
@interface SessionPanel : NSPanel
@property(nonatomic, strong) NSButton *allowButton;
@property(nonatomic, strong) NSButton *cancelButton;
- (NSModalResponse)runModal;
@end

@implementation SessionPanel
- (void)respond:(id)sender {
    [NSApp stopModalWithCode:sender == self.allowButton ? NSModalResponseOK : NSModalResponseCancel];
}
- (void)cancelOperation:(id)sender {
    [NSApp stopModalWithCode:NSModalResponseCancel];
}
- (NSModalResponse)runModal {
    return [NSApp runModalForWindow:self];
}
@end

static SessionPanel *sessionPanel(NSString *title, NSString *message) {
    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
    [NSApp activateIgnoringOtherApps:YES];
    NSTextField *body = [NSTextField wrappingLabelWithString:message];
    body.font = [NSFont systemFontOfSize:13];
    CGFloat height = ceil([body.cell cellSizeForBounds:NSMakeRect(0, 0, 424, 1000)].height) + 8;
    SessionPanel *panel = [[SessionPanel alloc] initWithContentRect:NSMakeRect(0, 0, 472, height + 120)
        styleMask:NSWindowStyleMaskTitled backing:NSBackingStoreBuffered defer:NO];
    panel.title = @"Wakivo";
    panel.hidesOnDeactivate = NO;
    NSTextField *heading = [NSTextField labelWithString:title];
    heading.font = [NSFont boldSystemFontOfSize:16];
    heading.frame = NSMakeRect(24, height + 76, 424, 24);
    body.frame = NSMakeRect(24, 66, 424, height);
    [panel.contentView addSubview:heading];
    [panel.contentView addSubview:body];
    panel.cancelButton = [NSButton buttonWithTitle:@"Cancel" target:panel action:@selector(respond:)];
    panel.allowButton = [NSButton buttonWithTitle:@"Allow session" target:panel action:@selector(respond:)];
    panel.cancelButton.frame = NSMakeRect(190, 16, 110, 34);
    panel.allowButton.frame = NSMakeRect(304, 16, 148, 34);
    panel.cancelButton.keyEquivalent = @"\r";
    [panel.contentView addSubview:panel.cancelButton];
    [panel.contentView addSubview:panel.allowButton];
    [panel setInitialFirstResponder:panel.cancelButton];
    [panel center];
    return panel;
}

static BOOL confirmSession(SessionPanel *panel) {
    panel.animationBehavior = NSWindowAnimationBehaviorNone;
    NSModalResponse response = [panel runModal];
    [panel orderOut:nil];
    return response == NSModalResponseOK;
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
        NSString *scope = allowed == Both ? @"prevent system sleep and change Low Power Mode" :
            allowed == Sleep ? @"prevent system sleep" : @"change Low Power Mode";
        NSString *message = [NSString stringWithFormat:
            @"Wakivo can %@ for up to %@. Approval ends automatically, even without a timer.%@ "
             "Keep your Mac ventilated. If you did not start this session, cancel.",
             scope, approvalDuration(seconds),
             (allowed & Sleep) ? @" When the session ends, including after a crash, Wakivo may "
             "request sleep if the lid is closed and no external display is connected." : @""];
        SessionPanel *panel = sessionPanel(@"Allow Wakivo to change system power settings?", message);
        if (!confirmSession(panel)) return 4;
#endif
        runLease(mode, ^int(const char *op, unsigned value) {
            BOOL start = !strcmp(op, "start");
            return request(helper, op, value, start ? allowed : 0, start ? seconds : 0);
        });
    }
}
