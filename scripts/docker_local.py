#!/usr/bin/env python3
"""Keep the ports published by mw env run on the host's loopback interface."""

import os
import sys


def local_ports(args):
    result = list(args)
    if args[:1] == ["run"]:
        for i, arg in enumerate(args):
            if arg == "-p":
                port = args[i + 1]
                host, container = port.split(":")
                if not host.isdecimal() or not container.isdecimal():
                    raise ValueError("Unexpected MobileWorld port mapping")
                result[i + 1] = "127.0.0.1:" + port
    return result


if __name__ == "__main__":
    binary = os.environ["MOBILEBENCH_DOCKER"]
    os.execv(binary, [binary, *local_ports(sys.argv[1:])])
