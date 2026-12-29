"""Collect live NetworkManager transitions without polling the system journal."""
from contextlib import contextmanager
from datetime import datetime
import os
from queue import Empty, SimpleQueue
import re
import subprocess
from threading import Thread

from linux.probes import wlan_events
from linux.wireless import campus_profiles, nm, split_terse


def campus_devices():
    devices = {}
    for row in nm('-f', 'DEVICE,TYPE,STATE,CON-UUID', 'device'):
        fields = split_terse(row)
        if len(fields) == 4 and fields[1] == 'wifi' and fields[3]:
            devices[fields[0]] = (fields[3], fields[2] == 'connected')
    campus = {p['connection.uuid'] for p in campus_profiles([v[0] for v in devices.values()])}
    return {dev: connected for dev, (uuid, connected) in devices.items() if uuid in campus}


def parse_monitor_line(line, state):
    dev, _, status = line.strip().partition(': ')
    if re.fullmatch(r"using connection '.*'", status):
        # A display name can be ambiguous. Confirm the active UUID and SSID instead.
        state.pop(dev, None)
        if dev in campus_devices():
            state[dev] = False
    elif dev in state:
        if status == 'connected' and not state[dev]:
            state[dev] = True
            return '8001'
        if status in ('disconnected', 'unavailable', 'device removed'):
            return '8003' if state.pop(dev) else None
        if status == 'connection failed':
            state.pop(dev)
            return '8002'


@contextmanager
def watch():
    try:
        proc = subprocess.Popen(['nmcli', 'monitor'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                encoding='utf-8', errors='replace', env=dict(os.environ, LC_ALL='C'))
    except OSError:
        yield wlan_events
        return

    pending = SimpleQueue()

    def listen():
        try:
            state = campus_devices()
            for line in proc.stdout:
                stamp = datetime.now().astimezone().isoformat(timespec='milliseconds')
                code = parse_monitor_line(line, state)
                if code:
                    pending.put(dict(time=stamp, event=code, source='nmcli', adapter=line.partition(': ')[0]))
        except (OSError, RuntimeError):
            proc.terminate()  # Fall back to the journal if the active UUID cannot be read.

    def drain(since):
        events = []
        while True:
            try:
                events.append(pending.get_nowait())
            except Empty:
                return events if events or thread.is_alive() else wlan_events(since)

    thread = Thread(target=listen, daemon=True)
    thread.start()
    try:
        yield drain
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        thread.join(timeout=2)
        proc.stdout.close()
