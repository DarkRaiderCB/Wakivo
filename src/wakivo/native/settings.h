// Included by the daemon and standalone recovery tool. No command, filename or original setting is supplied by a client.
#include <sys/stat.h>

static NSDictionary *loadState(NSString *path) {
    NSError *error = nil;
    NSData *bytes = [NSData dataWithContentsOfFile:path options:0 error:&error];
    if (!bytes) return error.code == NSFileReadNoSuchFileError ? @{} : nil;
    id state = [NSJSONSerialization JSONObjectWithData:bytes options:0 error:NULL];
    return [state isKindOfClass:NSDictionary.class] ? state : nil;
}

static BOOL saveState(NSDictionary *state, NSString *path) {
    NSData *bytes = [NSJSONSerialization dataWithJSONObject:state options:0 error:NULL];
    return bytes && [bytes writeToFile:path options:NSDataWritingAtomic error:NULL];
}

static BOOL valid(NSString *key, NSNumber *value) {
    if (![value isKindOfClass:NSNumber.class]) return NO;
    if (![@[@"sleep", @"b.lowpowermode", @"c.lowpowermode",
            @"b.powermode", @"c.powermode"] containsObject:key]) return NO;
    return [value isEqual:@0] || [value isEqual:@1] ||
           ([value isEqual:@2] && [key hasSuffix:@".powermode"]);
}

// Recovery is never cancelled by the expired lease. Each recovery command
// still has its own timeout and failed entries stay in the journal.
static BOOL applying;
static BOOL inTime(void) {
    return !applying || (!atomic_load(&revoked) && now() < workDeadline);
}

#ifdef WAKIVO_TEST
static BOOL safeToContinue(void) { return YES; }
static NSDictionary *readSettings(void) { return loadState(@FAKE); }
static BOOL setValue(NSString *key, NSNumber *value, int lock) {
    NSMutableDictionary *state = [readSettings() mutableCopy];
    if (!state || !valid(key, value)) return NO;
    if (applying && [key isEqual:@"sleep"] && !access(BASE "/delay", F_OK)) {
        TRACE("delay");
        sleep(5); // Simulate an unresponsive device before committing a write.
        if (!inTime()) return NO;
    }
    if (applying) TRACE("write");
    state[key] = value;
    return saveState(state, @FAKE);
}
#else
// The child inherits the journal lock on stdin. A daemon restart cannot race a late write.
static NSString *pmset(NSArray<NSString *> *args, int lock) {
    if (!inTime()) return nil;
    NSTask *task = [NSTask new];
    task.executableURL = [NSURL fileURLWithPath:@"/usr/bin/pmset"];
    task.arguments = args;
    task.environment = @{@"LC_ALL": @"C", @"PATH": @"/usr/bin:/bin:/usr/sbin:/sbin"};
    task.standardInput = [[NSFileHandle alloc] initWithFileDescriptor:lock closeOnDealloc:NO];
    NSPipe *pipe = [NSPipe pipe];
    task.standardOutput = pipe;
    task.standardError = NSFileHandle.fileHandleWithNullDevice;
    if (![task launchAndReturnError:nil]) return nil;
    for (int n = 0; n < 100 && inTime() && task.running; n++) usleep(50000);
    if (task.running) {
        [task terminate];
        if (task.running) kill(task.processIdentifier, SIGKILL);
        [task waitUntilExit];
        return nil;
    }
    if (task.terminationStatus) return nil;
    return [[NSString alloc] initWithData:pipe.fileHandleForReading.readDataToEndOfFile
                                encoding:NSUTF8StringEncoding];
}

static int currentLock;
static NSDictionary *readSettings(void) {
    NSString *summary = pmset(@[@"-g"], currentLock);
    NSString *custom = pmset(@[@"-g", @"custom"], currentLock);
    if (!summary || !custom) return nil;
    NSMutableDictionary *result = [NSMutableDictionary dictionary];
    NSString *source = nil;
    for (NSString *line in [[summary stringByAppendingFormat:@"\n%@", custom]
                            componentsSeparatedByString:@"\n"]) {
        if ([line hasSuffix:@":"]) {
            source = [line isEqual:@"Battery Power:"] ? @"b" :
                     [line isEqual:@"AC Power:"] ? @"c" : nil;
            continue;
        }
        NSScanner *scan = [NSScanner scannerWithString:line];
        NSString *name;
        NSInteger level;
        if (![scan scanUpToCharactersFromSet:NSCharacterSet.whitespaceCharacterSet intoString:&name]
            || ![scan scanInteger:&level]) continue;
#if defined(WAKIVO_TIMER_CI) && defined(WAKIVO_LIVE_CI)
        // Hosted VMs may expose only AC display idle time. Refuse any other baseline.
        if ([source isEqual:@"c"] && [name isEqual:@"displaysleep"] &&
            (level == 0 || level == 60)) result[@"sleep"] = @(level == 60);
#else
        NSString *key = [name isEqual:@"SleepDisabled"] ? @"sleep" :
            [source stringByAppendingFormat:@".%@", name];
        if (key && valid(key, @(level))) result[key] = @(level);
#endif
    }
    return result[@"sleep"] ? result : nil;
}

static BOOL setValue(NSString *key, NSNumber *value, int lock) {
    if (!valid(key, value)) return NO;
#if defined(WAKIVO_TIMER_CI) && defined(WAKIVO_LIVE_CI)
    if (![key isEqual:@"sleep"]) return NO;
    NSArray *args = @[@"-c", @"displaysleep", value.boolValue ? @"60" : @"0"];
    if (value.boolValue && !access(BASE "/fail-after-write", F_OK)) {
        if (pmset(args, lock) && [readSettings()[key] isEqual:@1])
            saveState(@{key: value}, @BASE "/verified-write");
        return NO;
    }
#else
    NSArray *args = [key isEqual:@"sleep"] ? @[@"-a", @"disablesleep", value.stringValue] :
        @[[@"-" stringByAppendingString:[key substringToIndex:1]],
          [key substringFromIndex:2], value.stringValue];
#endif
    return pmset(args, lock) != nil;
}

#import <IOKit/ps/IOPowerSources.h>
#import <IOKit/ps/IOPSKeys.h>
static BOOL safeToContinue(void) {
    struct stat console;
    if (stat("/dev/console", &console) || console.st_uid != allowed) return NO;
    if (NSProcessInfo.processInfo.thermalState >= NSProcessInfoThermalStateCritical) return NO;
    CFTypeRef info = IOPSCopyPowerSourcesInfo();
    if (!info) return NO;
    NSArray *sources = CFBridgingRelease(IOPSCopyPowerSourcesList(info));
    BOOL ok = sources != nil;
    for (id item in sources) {
        NSDictionary *s = (__bridge NSDictionary *)IOPSGetPowerSourceDescription(info, (__bridge CFTypeRef)item);
        if (!s) ok = NO;
        if ([s[@kIOPSPowerSourceStateKey] isEqual:@kIOPSBatteryPowerValue]) {
            double full = [s[@kIOPSMaxCapacityKey] doubleValue];
            double current = [s[@kIOPSCurrentCapacityKey] doubleValue];
            if (full <= 0 || current < full / 10.0) ok = NO;
        }
    }
    CFRelease(info);
    return ok;
}
#endif

// Metadata, never a pmset key. An old request must not put the Mac to sleep
// after a later login or a long-delayed profile reconnection.
static BOOL validSleepTime(id value) {
    return [value isKindOfClass:NSNumber.class] &&
           CFGetTypeID((__bridge CFTypeRef)value) == CFNumberGetTypeID() &&
           !CFNumberIsFloatType((__bridge CFNumberRef)value) && [value longLongValue] > 0;
}

typedef BOOL (*SleepRequest)(int lock, BOOL recoveryComplete);
static BOOL update(unsigned mode, int lock, SleepRequest afterRestore) {
    NSMutableDictionary *original = [loadState(@JOURNAL) mutableCopy];
    if (!original) return NO;
    if (!mode && !original.count)
        return unlink(JOURNAL) == 0 || errno == ENOENT;
    NSNumber *pending = original[@"sleepDue"];
    if (pending && (mode || original[@"sleep"] || !validSleepTime(pending))) return NO;
    if (pending && !afterRestore) [original removeObjectForKey:@"sleepDue"];
    if (!original.count) return unlink(JOURNAL) == 0 || errno == ENOENT;
    if (mode && (!inTime() || !safeToContinue())) return NO;
    NSDictionary *state = readSettings();
    if (!state || !state[@"sleep"]) return NO;
    if ((mode & Eco) && state.count < 2) return NO;
    NSMutableArray *keys = [state.allKeys mutableCopy];
    [keys removeObject:@"sleep"];
    [keys addObject:@"sleep"];
    // A disconnected power source must not prevent restoring system sleep.
    BOOL ok = YES;
    for (NSString *key in original) {
        if ([key isEqual:@"sleepDue"]) continue;
        if (!valid(key, original[key])) return NO;
        if (!state[key]) ok = NO;
    }
    if (!ok && mode) return NO;
    for (NSString *key in keys) {
        NSNumber *old = state[key];
        if (!valid(key, old)) return NO;
        if (mode & ([key isEqual:@"sleep"] ? Sleep : Eco)) {
            if ([old isEqual:@1]) continue;
            if (original[key]) return NO; // External change during our lease.
            original[key] = old;
            if (!saveState(original, @JOURNAL) || !inTime() || !safeToContinue() ||
                !setValue(key, @1, lock) ||
                ![readSettings()[key] isEqual:@1]) return NO;
        } else if (original[key]) {
            if ([old isEqual:@1] && (!setValue(key, original[key], lock) ||
                ![readSettings()[key] isEqual:original[key]])) {
                ok = NO;
                continue;
            }
            if (afterRestore && [key isEqual:@"sleep"] && [old isEqual:@1] &&
                [original[key] isEqual:@0] && CFGetTypeID((__bridge CFTypeRef)original[key]) == CFNumberGetTypeID())
                original[@"sleepDue"] = @(time(NULL));
            [original removeObjectForKey:key];
            if (!saveState(original, @JOURNAL)) return NO;
        }
    }
    if (afterRestore && original[@"sleepDue"]) {
        double age = difftime(time(NULL), [original[@"sleepDue"] longLongValue]);
        if (age >= 0 && age < 60) {
            if (!afterRestore(lock, ok && original.count == 1)) return NO;
        }
        [original removeObjectForKey:@"sleepDue"];
        if (original.count && !saveState(original, @JOURNAL)) return NO;
    }
    if (!original.count && unlink(JOURNAL) && errno != ENOENT) return NO;
    return ok;
}

static BOOL transaction(unsigned mode, SleepRequest afterRestore) {
    applying = mode != 0;
    int fd = open(BASE "/lock", O_CREAT | O_RDWR | O_NOFOLLOW, 0600);
    if (fd < 0) return NO;
#ifndef WAKIVO_TEST
    currentLock = fd;
#endif
    BOOL ok = !flock(fd, LOCK_EX | LOCK_NB) && update(mode, fd, afterRestore);
    close(fd);
    return ok;
}

static BOOL applySettings(unsigned mode) {
    return transaction(mode, NULL);
}
