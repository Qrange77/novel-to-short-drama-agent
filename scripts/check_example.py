"""Re-evaluate the bundled approved season from any working directory."""
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.exit(subprocess.call([sys.executable, "-m", "backend", "eval", "data/reviewed/season.json"], cwd=root))
