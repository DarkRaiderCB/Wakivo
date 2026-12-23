// Standalone administrator tool. No Python, XPC client or working daemon required.
#import "common.h"
#include <sys/file.h>
#include <time.h>
#include <stdatomic.h>
static uid_t allowed;
static atomic_bool revoked;
static uint64_t workDeadline;
static uint64_t now(void) { return clock_gettime_nsec_np(CLOCK_MONOTONIC); }
#include "settings.h"

#define JOB "/Library/LaunchDaemons/" SERVICE ".plist"
#define RECOVERY_DOMAIN "system/" SERVICE

static int launch(NSArray *args) {
    NSTask *task = [NSTask new];
    task.executableURL = [NSURL fileURLWithPath:@"/bin/launchctl"];
    task.arguments = args;
    task.standardOutput = task.standardError = NSFileHandle.fileHandleWithNullDevice;
    if (![task launchAndReturnError:nil]) return -1;
    for (int n = 0; n < 100 && task.running; n++) usleep(50000);
    if (task.running) { [task terminate]; return -1; }
    return task.terminationReason == NSTaskTerminationReasonExit ? task.terminationStatus : -1;
}

static BOOL trusted(const char *path, BOOL directory, BOOL optional) {
    struct stat st;
    if (lstat(path, &st)) return optional && errno == ENOENT;
    return !st.st_uid && !(st.st_mode & 022) &&
        (directory ? S_ISDIR(st.st_mode) : (S_ISREG(st.st_mode) && st.st_nlink == 1));
}

static BOOL inspect(void) {
    if (!trusted(BASE, YES, NO) || !trusted(JOURNAL, NO, YES) ||
        !trusted(BASE "/lock", NO, YES)) return NO;
    NSDictionary *journal = loadState(@JOURNAL);
    if (!journal) return NO;
    for (NSString *key in journal) {
        NSNumber *value = journal[key];
        if ([key isEqual:@"sleepDue"] && !journal[@"sleep"] && validSleepTime(value)) continue;
        if (!valid(key, value) || CFGetTypeID((__bridge CFTypeRef)value) == CFBooleanGetTypeID() ||
            CFNumberIsFloatType((__bridge CFNumberRef)value) || [value isEqual:@1]) return NO;
    }
    printf("Pending power settings: %lu\n", (unsigned long)journal.count);
    return YES;
}

static BOOL stopJob(void) {
    if (launch(@[@"print", @"system"])) return NO;
    int absent = launch(@[@"print", @RECOVERY_DOMAIN ".absent"]);
    if (absent <= 0) return NO;
    int state = launch(@[@"print", @RECOVERY_DOMAIN]);
    if (!state && launch(@[@"bootout", @RECOVERY_DOMAIN])) return NO;
    if (state && state != absent) return NO;
    for (int i = 0; i < 30; i++) {
        if (launch(@[@"print", @RECOVERY_DOMAIN]) == absent && !launch(@[@"print", @"system"])) return YES;
        usleep(100000);
    }
    return NO;
}

static BOOL removeFiles(void) {
    const char *paths[] = {JOB, CLIENT, SERVER, BASE "/remove.sh", BASE "/job.plist",
                           BASE "/lock", BASE "/recover"};
    for (size_t i = 0; i < sizeof(paths)/sizeof(paths[0]); ++i)
        if (unlink(paths[i]) && errno != ENOENT) return NO;
    return rmdir(BASE) == 0;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (geteuid() || argc != 2 || (strcmp(argv[1], "--status") &&
            strcmp(argv[1], "--restore-and-remove"))) {
            fputs("Administrator required. Use --status or --restore-and-remove.\n", stderr);
            return 2;
        }
        umask(077);
        if (!inspect()) {
            fputs("Unsafe installation or invalid recovery journal. No changes made.\n", stderr);
            return 1;
        }
        if (!strcmp(argv[1], "--status")) return 0;
        if (!trusted(JOB, NO, YES) || (!access(JOB, F_OK) &&
            (!trusted(BASE "/job.plist", NO, NO) ||
             ![NSFileManager.defaultManager contentsEqualAtPath:@JOB andPath:@BASE "/job.plist"]))) {
            fputs("Unexpected launch daemon file. Inspect before removal.\n", stderr);
            return 1;
        }
        if (!stopJob() || !inspect() || !applySettings(0) || !access(JOURNAL, F_OK)) {
            fputs("Recovery incomplete. The job may be stopped. Keep files and retry.\n", stderr);
            return 1;
        }
        if (!removeFiles()) {
            fputs("Power recovery complete. File removal incomplete.\n", stderr);
            return 1;
        }
        puts("No pending power changes. System helper removed.");
        return 0;
    }
}
