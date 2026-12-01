"""Terminal view for the independent 15-second / 60-second timed strategy.

Run in a second terminal while `python main.py` is running:
    python time_positions.py
"""
import os
import runpy
from pathlib import Path

os.environ["MASB_POSITION_STATE"] = "time"
runpy.run_path(str(Path(__file__).resolve().with_name("positions.py")), run_name="__main__")
