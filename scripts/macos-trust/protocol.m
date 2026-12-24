// Compile only into the disposable client. Exercise the helper's own checks
// independently of the production client's argument and dialog validation.
#ifndef WAKIVO_TEST
#error Requires the simulated service
#endif
#define main normalClient
#include "client.m"
#undef main

int main(int argc, char **argv) {
    if (argc != 2 || strcmp(argv[1], "protocol-check"))
        return normalClient(argc, argv);
    @autoreleasepool {
        xpc_connection_t server = xpc_connection_create_mach_service(
            SERVICE, NULL, XPC_CONNECTION_MACH_SERVICE_PRIVILEGED);
        if (!server || requireBuild(server, @SERVER)) return 3;
        xpc_connection_set_event_handler(server, ^(xpc_object_t event) { (void)event; });
        xpc_connection_activate(server);
        alarm(15);
        for (int variant = 0; variant < 4; variant++) {
            xpc_object_t msg = xpc_dictionary_create_empty();
            if (variant != 0) xpc_dictionary_set_string(msg, "op", "start");
            if (variant != 1) xpc_dictionary_set_string(msg, "mode", "invalid");
            if (variant == 3) xpc_dictionary_set_uint64(msg, "mode", Sleep);
            xpc_dictionary_set_uint64(msg, "allowed", Both);
            if (variant != 3) xpc_dictionary_set_uint64(msg, "seconds", 60);
            xpc_object_t reply = xpc_connection_send_message_with_reply_sync(server, msg);
            if (xpc_get_type(reply) != XPC_TYPE_DICTIONARY ||
                xpc_dictionary_get_int64(reply, "result") != 21) return 30 + variant;
        }
        if (request(server, "start", Sleep, Sleep, 0) != 21 ||
            request(server, "start", Sleep, Sleep, MaxApprovalSeconds + 1) != 21 ||
            request(server, "start", Eco, Sleep, 60) != 21 ||
            request(server, "start", Sleep, 0, 60) != 21 ||
            request(server, "refresh", Sleep, Sleep, 60) != 22 ||
            request(server, "status", 0, 0, 0) != 0) return 40;
        if (request(server, "start", Sleep, Sleep, MaxApprovalSeconds) != 0 ||
            request(server, "refresh", Both, Both, MaxApprovalSeconds) != 22 ||
            request(server, "refresh", Sleep, Sleep, 60) != 0 ||
            request(server, "stop", 0, 0, 0) != 0) return 41;
        return 0;
    }
}
