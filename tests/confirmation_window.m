// Drive a real alert and production session loop, without connecting to XPC.
#define main wakivoClientMain
#import "../src/wakivo/native/client.m"
#undef main
#include <assert.h>

int main(int argc, char **argv) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        NSAlert *alert = [NSAlert new];
        alert.messageText = @"Wakivo UI test";
        alert.informativeText = @"Closes automatically. No settings will change.";
        [alert addButtonWithTitle:@"Test cancel"];
        [alert addButtonWithTitle:@"Test allow"];
        NSTimer *timer = [NSTimer timerWithTimeInterval:0.8 repeats:NO block:^(NSTimer *t) {
            [alert.buttons[1] performClick:nil];
        }];
        [[NSRunLoop currentRunLoop] addTimer:timer forMode:NSModalPanelRunLoopMode];
        if (!confirmSession(alert)) return 4;
        // A real mouse dismissal can stop the outer loop after runModal returns.
        // performClick alone does not exercise this path.
        dispatch_async(dispatch_get_main_queue(), ^{ CFRunLoopStop(CFRunLoopGetMain()); });
        if (argc == 5) {
            // Menu integration test. Only the request transport is simulated.
            assert(!strcmp(argv[1], "lease") && !strcmp(argv[2], "3"));
            assert(atoi(argv[3]) > 0 && atoi(argv[3]) <= 900 && atoi(argv[4]) == 1);
            runLease(1, ^int(const char *op, unsigned mode) {
                assert(![NSThread isMainThread]);
                assert(mode == (strcmp(op, "stop") ? 1 : 0));
                return 0;
            });
        }
        __block unsigned calls = 0;
        runLease(1, ^int(const char *op, unsigned mode) {
            assert(![NSThread isMainThread]);
            if (!calls) usleep(150000); // Let dismissal run before the simulated reply.
            if (calls == 0) assert(!strcmp(op, "start") && mode == 1);
            else if (calls <= 3) assert(!strcmp(op, "refresh") && mode == calls);
            else assert(calls == 4 && !strcmp(op, "stop") && mode == 0);
            calls++;
            return 0;
        });
    }
}
