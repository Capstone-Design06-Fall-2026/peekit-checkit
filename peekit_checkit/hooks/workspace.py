"""Run from the plugin directory, including Claude's versioned plugin cache."""
import importlib.util
import sys
from pathlib import Path

# The cache folder may have another name, so load the plugin root as the package it is.
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("peekit_checkit", root / "__init__.py",
                                              submodule_search_locations=[str(root)])
sys.modules["peekit_checkit"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sys.modules["peekit_checkit"])
from peekit_checkit.runtime.host import main  # noqa: E402

if __name__ == "__main__":
    main()
