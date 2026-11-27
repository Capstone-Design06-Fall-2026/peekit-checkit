"""Run from the plugin directory, including Claude's versioned plugin cache."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.host import main

if __name__ == "__main__":
    main()
