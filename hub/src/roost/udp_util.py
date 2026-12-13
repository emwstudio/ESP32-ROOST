import errno
import time


def bind_udp_socket(sock, port: int, retry_seconds: float = 5) -> None:
    deadline = time.monotonic() + retry_seconds
    while True:
        try:
            sock.bind(("0.0.0.0", port))
            return
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
