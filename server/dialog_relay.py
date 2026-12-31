#!/usr/bin/python3 -I
"""SSH forced-command endpoint. Forwards a single request to a local Codex socket."""
import json
import socket
import sys


def main():
    data=json.loads(sys.stdin.buffer.readline(600000))
    if not isinstance(data,dict) or set(data)-{'thread','text','group','channel','notifications','family','space','guest','document'}:
        raise ValueError()
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(905)
        sock.connect('/run/yagpt-dialog.sock')
        sock.sendall(json.dumps(data).encode()+b'\n')
        line=sock.makefile('rb').readline(2000000)
        if line:
            sys.stdout.buffer.write(line)
        else:
            raise ConnectionError()


if __name__=='__main__':
    main()
