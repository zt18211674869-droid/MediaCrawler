"""按本轮确认的工作表和列导出建标样本，保留可回查的原始行号。"""

import argparse
import csv
import json
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from intake_receipt import require_dialog_submission
from intake_sources import is_analysis_text, text_encoding


def verify_file(path, fingerprint):
    stat = path.stat()
    if {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns} != fingerprint:
        raise ValueError(f"{path.name} 在数据范围确认后发生变化，请重新打开表单核对样本。")


def selected_rows(rows, table):
    def positions(columns):
        return [(int(col["id"]) - 1, col) for col in columns]

    analysis = positions(table["columns"])
    references = positions(table.get("references", []))
    header = table["header_row"]
    for number, row in enumerate(rows, start=1):
        if number <= header:
            continue
        fields = [(col, row[index]) for index, col in analysis if 0 <= index < len(row)]
        context = [(col, row[index]) for index, col in references if 0 <= index < len(row)]
        yield number, fields, context


def file_rows(path, tables):
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        with closing(load_workbook(path, read_only=True, data_only=True, keep_links=False)) as book:
            for table in tables:
                sheet = book[table["table_id"]]
                sheet.reset_dimensions()
                for number, fields, context in selected_rows(sheet.values, table):
                    yield table, number, fields, context
        return
    table, = tables
    extension = path.suffix.lower()
    with path.open(encoding=text_encoding(path), newline="") as stream:
        if extension in (".csv", ".tsv"):
            rows = csv.reader(stream, delimiter="\t" if extension == ".tsv" else ",")
            for number, fields, context in selected_rows(rows, table):
                yield table, number, fields, context
        elif extension == ".jsonl":
            for number, line in enumerate(stream, start=1):
                if line.strip():
                    item = json.loads(line)
                    if isinstance(item, dict):
                        fields = [(col, item.get(col["id"])) for col in table["columns"]]
                        context = [(col, item.get(col["id"])) for col in table.get("references", [])]
                        yield table, number, fields, context
        elif extension == ".txt":
            for number, line in enumerate(stream, start=1):
                yield table, number, [(table["columns"][0], line.rstrip("\r\n"))], []
        else:
            raise ValueError(f"不支持读取 {extension} 文件")


def records(intake):
    require_dialog_submission(intake)
    if intake.get("mode") != "data" or intake.get("mapping_version") != 1:
        raise ValueError("请先在构建弹窗选择用来生成标签的文字，再点击「开始构建」。")
    for index, source in enumerate(intake["sources"], start=1):
        path = Path(source["path"])
        verify_file(path, source["fingerprint"])
        for table, number, cells, context in file_rows(path, source["tables"]):
            fields = [{**col, "text": value} for col, value in cells if is_analysis_text(value)]
            if fields:
                references = [{**col, "value": value} for col, value in context if value is not None and value != ""]
                yield {"source": f"S{index}", "file": source["name"], "table": table["label"],
                       "row": number, "kind": table["kind"], "fields": fields, "references": references}
        verify_file(path, source["fingerprint"])
    for number, line in enumerate(intake.get("pasted_text", "").splitlines(), start=1):
        if is_analysis_text(line):
            yield {"source": "paste", "file": "本轮粘贴", "table": "粘贴材料", "row": number,
                   "kind": intake["pasted_kind"], "fields": [{"id": "text", "label": "原文", "text": line}],
                   "references": []}


def write_records(intake, output):
    if output.exists():
        raise FileExistsError(f"输出文件已存在，请使用新文件名：{output}")
    count = 0
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as stream:
            for record in records(intake):
                stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                count += 1
        if not count:
            raise ValueError("已确认的范围内没有可用于建标的文本，请重新核对字段和样本。")
        if os.name == "nt":
            temp_path.rename(output)
        else:
            os.link(temp_path, output)
    finally:
        temp_path.unlink(missing_ok=True)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intake", required=True, type=Path, help="表单已确认的构建设置 JSON")
    parser.add_argument("--output", required=True, type=Path, help="本轮新的 UTF-8 JSONL 样本文件")
    args = parser.parse_args()
    try:
        intake = json.loads(args.intake.read_text(encoding="utf-8-sig"))
        count = write_records(intake, args.output)
    except (OSError, KeyError, TypeError, ValueError, csv.Error) as exc:
        print(f"读取确认范围失败：{exc}", file=sys.stderr)
        return 1
    print(f"已从确认范围提取 {count} 行文本记录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
