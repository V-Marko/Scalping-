"""Deprecated compatibility launcher; use time_positions.py."""
import runpy
from pathlib import Path
import os

os.environ["MASB_POSITION_STATE"] = "time"
runpy.run_path(str(Path(__file__).resolve().with_name("positions.py")), run_name="__main__")
