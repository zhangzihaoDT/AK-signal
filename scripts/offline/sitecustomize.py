"""Block Python network calls in offline tests, including Python subprocesses."""
import sys


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError(f"Offline test attempted network access: {event}")


sys.addaudithook(deny_network)
