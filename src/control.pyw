"""Compatibility entry for existing Windows shortcuts."""
from pathlib import Path
import runpy
import sys

entry = Path(__file__).resolve().parents[1] / 'desktop' / 'src' / 'control.pyw'
sys.path.insert(0, str(entry.parent))
runpy.run_path(str(entry), run_name='__main__')
