// Private, fixed protocol. Production and test endpoints never share an identity.
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#include <xpc/xpc.h>
#include <unistd.h>

#if defined(WAKIVO_TEST) || defined(WAKIVO_LIVE_CI)
#define SERVICE "io.wakivo.power.test"
#else
#define SERVICE "io.wakivo.power"
#endif
#define BASE "/Library/PrivilegedHelperTools/" SERVICE
#define CLIENT BASE "/client"
#define SERVER BASE "/helper"
#define JOURNAL BASE "/pending.json"
#define FAKE BASE "/simulated.json"
enum { Sleep = 1, Eco = 2, Both = 3, MaxApprovalSeconds = 12 * 3600 };

// Trust only the locally approved executable in the root-controlled directory.
static inline int requireBuild(xpc_connection_t peer, NSString *path) {
    SecStaticCodeRef code = NULL;
    CFDictionaryRef info = NULL;
    NSURL *url = [NSURL fileURLWithPath:path];
    if (SecStaticCodeCreateWithPath((__bridge CFURLRef)url, 0, &code)) return -1;
    OSStatus status = SecCodeCopySigningInformation(code, kSecCSSigningInformation, &info);
    CFRelease(code);
    if (status || !info) return -1;
    NSDictionary *data = CFBridgingRelease(info);
    NSData *hash = data[(__bridge NSString *)kSecCodeInfoUnique];
    if (hash.length != 20) return -1;
    NSMutableString *req = [NSMutableString stringWithString:@"cdhash H\""];
    const unsigned char *bytes = hash.bytes;
    for (NSUInteger i = 0; i < hash.length; ++i) [req appendFormat:@"%02x", bytes[i]];
    [req appendString:@"\""];
    return xpc_connection_set_peer_code_signing_requirement(peer, req.UTF8String);
}
