"""Select the OS integrations once, before starting the panel or monitor."""
from runtime import WINDOWS

if WINDOWS:
    from windows import credentials, probes, system, tray, wireless
else:
    from linux import credentials, probes, system, tray, wireless

__all__ = ['credentials', 'probes', 'system', 'tray', 'wireless']
