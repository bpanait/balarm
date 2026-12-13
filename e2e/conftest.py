import sys
from pathlib import Path

# Make `import harness` work regardless of where pytest is started.
sys.path.insert(0, str(Path(__file__).resolve().parent))
