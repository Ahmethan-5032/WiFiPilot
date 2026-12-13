"""Run PyInstaller inside the isolated build environment, never at app startup."""
from concurrent.futures import ThreadPoolExecutor
import sys
import threading


def freeze(args):
    from PyInstaller.__main__ import run
    # Dependency analysis recurses deeply on Windows. Reserve stack space for
    # this worker only. Future.result() propagates build errors to the caller.
    previous = threading.stack_size(16 * 1024 * 1024)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(run, args).result()
    finally:
        threading.stack_size(previous)


if __name__ == '__main__':
    freeze(sys.argv[1:])
