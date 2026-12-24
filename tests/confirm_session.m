// Exercise the production dialog lifecycle without a window server or XPC.
#define main wakivoClientMain
#import "../src/wakivo/native/client.m"
#undef main
#include <assert.h>

@interface DialogProbe : NSObject
@property NSWindowAnimationBehavior animationBehavior;
@property NSModalResponse result;
@property BOOL responded;
@property BOOL hidden;
@end

@implementation DialogProbe
- (NSWindow *)window { return (NSWindow *)self; }
- (NSModalResponse)runModal {
    assert(self.animationBehavior == NSWindowAnimationBehaviorNone);
    self.responded = YES;
    return self.result;
}
- (void)orderOut:(id)sender {
    assert(self.responded);
    self.hidden = YES;
}
@end

int main(void) {
    @autoreleasepool {
        assert([approvalDuration(MaxApprovalSeconds) isEqualToString:@"12 hours"]);
        assert([approvalDuration(14400) isEqualToString:@"4 hours"]);
        assert([approvalDuration(3661) isEqualToString:@"1 hour 1 minute 1 second"]);
        assert([approvalDuration(120) isEqualToString:@"2 minutes"]);
        assert([approvalDuration(45) isEqualToString:@"45 seconds"]);
        for (NSNumber *value in @[@(NSAlertFirstButtonReturn), @(NSAlertSecondButtonReturn),
                                  @(NSModalResponseAbort)]) {
            DialogProbe *probe = [DialogProbe new];
            probe.result = value.integerValue;
            BOOL allowed = confirmSession((NSAlert *)probe);
            assert(probe.hidden);
            assert(allowed == (probe.result == NSAlertSecondButtonReturn));
        }
    }
    return 0;
}
