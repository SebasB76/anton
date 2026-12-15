import sys
from pathlib import Path

Path(sys.argv[1], "note.txt").write_text("anton qué opina de la cuota del paseo", encoding="utf-8")
