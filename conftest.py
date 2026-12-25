import sys
from pathlib import Path

# Add shared directory to sys.path so tests can import modules directly
shared_path = Path(__file__).parent / "shared"
if str(shared_path) not in sys.path:
    sys.path.insert(0, str(shared_path))
