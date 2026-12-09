"""Leave the cameras as they were found, however a tool ends.

A capture process that outlives its tool keeps the camera busy, and the next
tool then sees triggers and exposures but no frames. A camera left in trigger
mode gives no pictures to anything else. Both are undone on exit, including
when the tool is killed by a signal.
"""
import atexit
import signal
import subprocess
import sys


def on_exit(streams, devices):
    """Stop these capture processes and return these cameras to free running at exit."""
    def undo():
        for stream in streams:
            if stream.poll() is None:
                stream.terminate()
                try:
                    stream.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    stream.kill()
        for device in devices:
            subprocess.run(['v4l2-ctl', '-d', device, '-c', 'backlight_compensation=0'],
                           check=False, capture_output=True)

    atexit.register(undo)
    for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(number, lambda *_: sys.exit(1))
