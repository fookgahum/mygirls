import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from persona_runtime.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["eval", *sys.argv[1:]]))
