import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .models import Status
from .service import extract_poems_from_file


def main() -> int:
    parser = argparse.ArgumentParser(description="Поиск стихотворений в файле через входной слой 3.1.")
    parser.add_argument("path", type=Path, help="Путь к загруженному файлу")
    args = parser.parse_args()
    result = extract_poems_from_file(args.path)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    if result.status == Status.OK and not result.poems:
        print("Стихотворений не найдено.", file=sys.stderr)
    return 0 if result.status == Status.OK else 1


if __name__ == "__main__":
    raise SystemExit(main())
