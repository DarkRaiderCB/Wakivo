// Drive a real alert and production session loop, without connecting to XPC.
#define main wakivoClientMain
#import "../src/wakivo/native/client.m"
#undef main
#include <assert.h>

int main(int argc, char **argv) {
    @autoreleasepool {
        fprintf(stderr, "probe: main\n");
        SessionPanel *panel = sessionPanel(@"Wakivo UI test",
            @"Closes automatically. No settings will change.");
        panel.allowButton.title = @"Test allow";
        panel.cancelButton.title = @"Test cancel";
        BOOL cancel = argc == 2 && !strcmp(argv[1], "--cancel");
        // The Intel runner can take several seconds to present its first
        // window. Start the click delay only after AppKit orders it onscreen.
        __block NSTimeInterval shown = 0;
        NSTimer *timer = [NSTimer timerWithTimeInterval:0.1 repeats:YES block:^(NSTimer *t) {
            if (!panel.visible) return;
            NSTimeInterval now = NSProcessInfo.processInfo.systemUptime;
            if (!shown) {
                fprintf(stderr, "probe: visible\n");
                shown = now;
            }
            if (now - shown < 0.8) return;
            [t invalidate];
            [(cancel ? panel.cancelButton : panel.allowButton) performClick:nil];
        }];
        [[NSRunLoop currentRunLoop] addTimer:timer forMode:NSModalPanelRunLoopMode];
        fprintf(stderr, "probe: presenting\n");
        if (!confirmSession(panel)) return 4;
        assert(!cancel);
        fprintf(stderr, "probe: dismissed\n");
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
