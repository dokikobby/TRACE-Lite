"""Create results.csv from a transaction file.

    python export_results.py                      # transactions.csv -> results.csv
    python export_results.py data.csv -o out.csv --audit audit.json
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from trace_lite.config import ConfigError, load_columns, load_config
from trace_lite.ingest import IngestError, load_csv
from trace_lite.pipeline import analyze
from trace_lite.report import audit_json, results_csv

ROOT = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Оценка транзакций и экспорт results.csv")
    parser.add_argument("source", nargs="?", type=Path, default=ROOT / "transactions.csv")
    parser.add_argument("-o", "--output", type=Path, default=ROOT / "results.csv")
    parser.add_argument("--audit", type=Path, help="сохранить полный расчёт оценок в JSON")
    args = parser.parse_args(argv)
    if args.source.resolve() in {p.resolve() for p in (args.output, args.audit) if p}:
        print("Ошибка: нельзя записать результат поверх исходного файла.", file=sys.stderr)
        return 1
    try:
        dataset = load_csv(args.source.read_bytes(), load_columns(), args.source.name)
        analysis = analyze(dataset, load_config())
        text = results_csv(analysis)
        args.output.write_text(text, encoding="utf-8", newline="")
        if args.audit:
            args.audit.write_text(audit_json(analysis), encoding="utf-8")
    except (IngestError, ConfigError, OSError, ValueError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1
    levels = Counter(score.level for score in analysis.transactions.values())
    print(f"Операций: {len(dataset.transactions)} → {args.output}")
    print("Уровни: " + ", ".join(f"{name} {levels[name]}" for name in ("высокий", "средний", "низкий")))
    print(f"Правила {analysis.versions['rules_version']}, настройки {analysis.versions['config_sha256'][:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
