import os
import sys
import tempfile
from pathlib import Path

os.environ["WEBPRINT_DATA"] = tempfile.mkdtemp(prefix="webprint-test-")
os.environ["WEBPRINT_PRINTER"] = "brother"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
