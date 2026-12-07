#!/usr/bin/env python3
"""Forward the podman machine's unix API socket to TCP 127.0.0.1:23755, so
containers in the podman VM can reach rootless podman via
host.containers.internal:23755 (unix sockets do not bridge through the VM's
file mounts)."""
import socket, threading, os

SOCK = "/var/folders/w1/8j9t29vx3plbrccgb10vrpg40000gn/T/podman/podman-machine-default-api.sock"
PORT = 23755

def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    finally:
        try: b.shutdown(socket.SHUT_WR)
        except OSError: pass

srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", PORT))
srv.listen(16)
print(f"forwarding 127.0.0.1:{PORT} -> {SOCK}", flush=True)
while True:
    client, _ = srv.accept()
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    upstream.connect(SOCK)
    threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
    threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()
