#!/usr/bin/env python3
"""Cliente IPC directo para la shell viva de Caparazón.

Uso interno de caparazon-shell-ipc.sh (respaldo cuando no hay compilador C):
recibe la carpeta de la shell y los argumentos del IPC, localiza el socket
de la instancia viva en $XDG_RUNTIME_DIR/quickshell y escribe el
StringCallCommand de Quickshell sin lanzar el CLI completo de Qt.

Sale con 0 si entregó el mensaje; con otro código el wrapper recurre a
`quickshell -p <ruta> ipc call`.
"""

from __future__ import annotations

import os
import socket
import struct
import sys


def find_socket(target_dir: str) -> str | None:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    by_pid = os.path.join(runtime, "quickshell", "by-pid")
    try:
        entries = os.listdir(by_pid)
    except OSError:
        return None

    target = os.path.realpath(target_dir)
    best_pid = -1
    best_socket: str | None = None
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                argv = [part.decode("utf-8", "surrogateescape")
                        for part in handle.read().split(b"\0") if part]
        except OSError:
            continue
        if not argv or os.path.basename(argv[0]) != "quickshell":
            continue
        matches = False
        for index, arg in enumerate(argv[1:], 1):
            if arg in ("-p", "--path") and index + 1 < len(argv):
                value = argv[index + 1]
                if value == target_dir or os.path.realpath(value) == target:
                    matches = True
                    break
        if not matches or pid <= best_pid:
            continue
        candidate = os.path.join(by_pid, entry, "ipc.sock")
        if os.path.exists(candidate):
            best_pid = pid
            best_socket = candidate
    return best_socket


def qstring(value: str) -> bytes:
    encoded = value.encode("utf-16-be")
    return struct.pack(">I", len(encoded)) + encoded


def send_call(socket_path: str, target: str, function: str,
              arguments: list[str]) -> bool:
    message = (
        bytes([3])
        + qstring(target)
        + qstring(function)
        + struct.pack(">I", len(arguments))
        + b"".join(qstring(arg) for arg in arguments)
    )
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.connect(socket_path)
            sock.sendall(message)
            return True
    except OSError:
        return False


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        return 2
    target_dir = argv[1]
    ipc = argv[2:]
    socket_path = find_socket(target_dir)
    if socket_path is None:
        return 3
    if not send_call(socket_path, ipc[0], ipc[1], ipc[2:]):
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
