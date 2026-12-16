# vim: ts=4 sw=4 tw=100 et ai si
#
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: BSD-3-Clause
#
# Author: Artem Bityutskiy <artem.bityutskiy@linux.intel.com>

"""
A TCP relay, which runs in the test process and forwards TCP connections to a port on the loopback
interface. The relay can stop forwarding and keep the connections open, like a host that froze or
went away without closing its TCP connections.

Public classes overview.

    - 'TCPRelay' - a TCP relay to a port on the loopback interface.
"""

from __future__ import annotations

import contextlib
import selectors
import socket
import threading
import typing

from pepclibs.helperlibs import ClassHelpers

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any, Final

# How often the relay threads check whether to stop forwarding or to exit, in seconds.
_POLL_INTERVAL: Final = 0.1

class TCPRelay(ClassHelpers.SimpleCloseContext):
    """A TCP relay to a port on the loopback interface, which runs in the test process."""

    def __init__(self, port: int):
        """
        Initialize a class instance and start the relay on a free port of the loopback interface.

        Args:
            port: The port on the loopback interface to forward the connections to.
        """

        self._target_port = port

        # Set when the relay stops forwarding.
        self._frozen = threading.Event()
        # Set when the relay is closed.
        self._closing = threading.Event()

        self._socks: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

        self._listener = socket.create_server(("127.0.0.1", 0))
        self._listener.settimeout(_POLL_INTERVAL)
        self.port: int = self._listener.getsockname()[1]

        self._start_thread(self._serve)

    def close(self):
        """Close all connections and stop the relay."""

        self._closing.set()

        with self._lock:
            socks = [self._listener, *self._socks]
            threads = list(self._threads)

        for sock in socks:
            with contextlib.suppress(OSError):
                sock.close()

        for thread in threads:
            thread.join(timeout=10)

    def _start_thread(self, target: Callable[..., None], *args: Any):
        """
        Start a relay thread.

        Args:
            target: The function the thread runs.
            *args: The arguments to pass to 'target'.
        """

        thread = threading.Thread(target=target, args=args, daemon=True)
        with self._lock:
            self._threads.append(thread)
        thread.start()

    def stop_forwarding(self):
        """
        Stop forwarding data. Keep the connections open and stop reading from them, so the peers
        get no data and no TCP connection close.
        """

        self._frozen.set()

    @staticmethod
    def _forward(src: socket.socket, dst: socket.socket) -> bool:
        """
        Forward the data available in 'src' to 'dst'.

        Args:
            src: The socket to read from.
            dst: The socket to write to.

        Returns:
            'False' if no more data can be forwarded from 'src' to 'dst', 'True' otherwise.
        """

        try:
            data = src.recv(65536)
            if data:
                dst.sendall(data)
                return True
        except OSError:
            pass

        with contextlib.suppress(OSError):
            dst.shutdown(socket.SHUT_WR)
        return False

    def _relay(self, client: socket.socket) -> None:
        """
        Forward a client connection to the target port until both sides close it, or until the
        relay stops forwarding or is closed.

        Args:
            client: The socket of the client connection.
        """

        try:
            server = socket.create_connection(("127.0.0.1", self._target_port), timeout=10)
        except OSError:
            client.close()
            return

        server.settimeout(None)
        with self._lock:
            self._socks.append(server)

        with selectors.DefaultSelector() as sel:
            sel.register(client, selectors.EVENT_READ, data=(client, server))
            sel.register(server, selectors.EVENT_READ, data=(server, client))

            while sel.get_map() and not self._frozen.is_set() and not self._closing.is_set():
                for key, _ in sel.select(timeout=_POLL_INTERVAL):
                    src, dst = key.data
                    if not self._forward(src, dst):
                        sel.unregister(src)

        # A frozen relay keeps the sockets open until the relay is closed.
        self._closing.wait()

    def _serve(self) -> None:
        """Accept client connections and start a relay thread for each of them."""

        while not self._closing.is_set():
            try:
                client, _ = self._listener.accept()
            except socket.timeout:
                # Do not catch 'TimeoutError' instead: Python 3.9 raises 'socket.timeout' here,
                # which is not a 'TimeoutError' subclass before Python 3.10.
                continue
            except OSError:
                return

            client.settimeout(None)
            with self._lock:
                self._socks.append(client)

            self._start_thread(self._relay, client)
