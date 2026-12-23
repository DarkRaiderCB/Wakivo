// Unprivileged XPC test only. No power operations, shell execution or file access.
#include <dispatch/dispatch.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <xpc/xpc.h>

#ifdef LISTENER
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    xpc_connection_t listener = xpc_connection_create_mach_service(
        argv[1], NULL, XPC_CONNECTION_MACH_SERVICE_LISTENER);
    if (!listener) return 3;
    xpc_connection_set_event_handler(listener, ^(xpc_object_t peer) {
        if (xpc_get_type(peer) != XPC_TYPE_CONNECTION) return;
        if (xpc_connection_set_peer_code_signing_requirement(peer, argv[2])) {
            xpc_connection_cancel(peer);
            return;
        }
        xpc_connection_set_event_handler(peer, ^(xpc_object_t message) {
            if (xpc_get_type(message) != XPC_TYPE_DICTIONARY) return;
            if (xpc_connection_get_euid(peer) != getuid()) return;
            if (!xpc_dictionary_get_bool(message, "ping")) return;
            xpc_object_t reply = xpc_dictionary_create_reply(message);
            if (!reply) return;
            xpc_dictionary_set_bool(reply, "pong", true);
            xpc_connection_send_message(peer, reply);
            xpc_release(reply);
        });
        xpc_connection_activate(peer);
    });
    xpc_connection_activate(listener);
    dispatch_main();
}
#else
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    xpc_connection_t server = xpc_connection_create_mach_service(argv[1], NULL, 0);
    if (!server || xpc_connection_set_peer_code_signing_requirement(server, argv[2])) return 3;
    xpc_connection_set_event_handler(server, ^(xpc_object_t event) { (void)event; });
    xpc_connection_activate(server);
    xpc_object_t request = xpc_dictionary_create_empty();
    xpc_dictionary_set_bool(request, "ping", true);
    xpc_object_t response = xpc_connection_send_message_with_reply_sync(server, request);
    if (xpc_get_type(response) == XPC_TYPE_ERROR) {
        if (response == XPC_ERROR_PEER_CODE_SIGNING_REQUIREMENT) return 10;
        if (response == XPC_ERROR_CONNECTION_INVALID) return 11;
        if (response == XPC_ERROR_CONNECTION_INTERRUPTED) return 12;
        return 13;
    }
    if (xpc_get_type(response) != XPC_TYPE_DICTIONARY ||
        !xpc_dictionary_get_bool(response, "pong")) return 4;
    puts(BUILD_LABEL);
    return 0;
}
#endif
