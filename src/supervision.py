"""Linux pipe supervision for Docker clients. Container cleanup belongs to SandboxManager."""
import os
import selectors
import subprocess
import time


def remaining(end):
    seconds = end-time.monotonic()
    if seconds <= 0:
        raise TimeoutError("deadline reached")
    return seconds


def capture(argv, end, data=None, *, stdout_limit=2 << 20, stderr_limit=64 << 10):
    remaining(end)
    buffers = [bytearray(), bytearray()]
    limits = (stdout_limit, stderr_limit)
    pending = memoryview(data or b"")
    with selectors.DefaultSelector() as selector:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE if pending else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        try:
            for index, stream in enumerate((proc.stdout, proc.stderr)):
                selector.register(stream, selectors.EVENT_READ, index)
            if proc.stdin:
                os.set_blocking(proc.stdin.fileno(), False)
                selector.register(proc.stdin, selectors.EVENT_WRITE)
            while selector.get_map():
                for key, mask in selector.select(min(remaining(end), 60)):
                    if mask & selectors.EVENT_WRITE:
                        try:
                            pending = pending[os.write(key.fd, pending[:65536]):]
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            pending = memoryview(b"")
                        if not pending:
                            selector.unregister(key.fd)
                            proc.stdin.close()
                    else:
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            selector.unregister(key.fd)
                            continue
                        buf = buffers[key.data]
                        if len(buf)+len(chunk) > limits[key.data]:
                            raise RuntimeError("Docker transport output limit exceeded")
                        buf.extend(chunk)
            code = proc.wait(timeout=remaining(end))
            return subprocess.CompletedProcess(argv, code, *map(bytes, buffers))
        except subprocess.TimeoutExpired:
            raise TimeoutError("Docker deadline reached") from None
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream:
                    stream.close()
