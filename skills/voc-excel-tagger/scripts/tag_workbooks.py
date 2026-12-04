"""Prepare confirmed Excel rows for semantic tagging and write checked results to copies."""

import argparse
import hashlib
import json
import sys
import tempfile
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from copy import copy
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from workbooks import load_taxonomy, normalized_header, record_key


TAG_COLUMNS = {
    "post": ("帖子维度相关性", "帖子命中标签"),
    "comment": ("评论维度相关性", "评论命中标签"),
    "text": ("维度相关性", "命中标签"),
}
STATUS_TEXT = {"review": "待复核", "pending": "待打标", "failed": "打标失败"}
STATUS_COUNTS = ("matched", "unmatched", "review", "pending", "failed")
BAD_XML = frozenset(range(32)) - {9, 10, 13}


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def iter_jsonl(path):
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name} 第 {number} 行不是有效 JSON：{exc.msg}") from exc
            if not isinstance(data, dict):
                raise ValueError(f"{path.name} 第 {number} 行应是一条 JSON 对象")
            yield data


@contextmanager
def output_directory(path):
    path = path.resolve()
    if path.exists():
        raise FileExistsError(f"输出目录已存在，请选择新目录：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        staging = Path(scratch) / "outputs"
        staging.mkdir()
        yield staging
        if path.exists():
            raise FileExistsError(f"输出目录已存在，请选择新目录：{path}")
        staging.rename(path)


def checked_path(source):
    path = Path(source["path"])
    stat = path.stat()
    if path.suffix.lower() != ".xlsx" or {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns} != source["fingerprint"]:
        raise ValueError(f"{source['name']} 已变化，请在弹窗重新选择并确认本轮文件。")
    return path


def intake_config(path):
    content = path.read_bytes()
    intake = json.loads(content.decode("utf-8-sig"))
    if not isinstance(intake, dict) or intake.get("submitted_via") != "tagging_dialog":
        raise ValueError("请先打开本轮打标弹窗，选择字典和待打标 Excel 后点击「开始打标」。")
    dictionary = checked_path(intake["taxonomy"])
    sources = intake.get("sources")
    if not sources:
        raise ValueError("没有确认待打标工作簿")
    paths = set()
    for source in sources:
        candidate = checked_path(source).resolve()
        if candidate == dictionary.resolve() or candidate in paths:
            raise ValueError("待打标工作簿与字典重复，或同一数据文件重复选择")
        paths.add(candidate)
        if not source["tables"]:
            raise ValueError(f"{source['name']} 没有确认要打标的工作表")
    return intake, dictionary, hashlib.sha256(content).hexdigest()


def raw_fields(values, columns):
    fields, seen = [], set()
    for column in columns:
        col = column["id"]
        value = values[col - 1] if col <= len(values) else None
        literal = value.strip() if isinstance(value, str) else ""
        if literal and literal not in seen:
            fields.append({"column": col, "label": column["label"], "text": literal})
            seen.add(literal)
    return fields


def level_for(kind, headers, values):
    if kind != "comment":
        return kind
    level_headers = {normalized_header(name) for name in ("层级", "评论或回复", "评论类型")}
    for index, header in enumerate(headers):
        if normalized_header(header) in level_headers and index < len(values):
            value = str(values[index] or "").strip().casefold()
            if "回复" in value or "reply" in value or value in {"2", "2.0"}:
                return "reply"
    return "comment"


def source_records(source, number):
    path = checked_path(source)
    with closing(load_workbook(path, read_only=True, data_only=True, keep_links=False)) as workbook:
        seen = set()
        for table in source["tables"]:
            name, header_row, kind = table["sheet"], table["header_row"], table["kind"]
            columns = table["columns"]
            if name in seen or kind not in TAG_COLUMNS or not columns or type(header_row) is not int or header_row < 1:
                raise ValueError(f"{source['name']} · {name} 的已确认范围无效")
            seen.add(name)
            sheet = workbook[name]
            sheet.reset_dimensions()
            rows = sheet.iter_rows(min_row=header_row, values_only=True)
            headers = next(rows, ())
            col_ids = [column["id"] for column in columns]
            if (not headers or any(type(col) is not int or not 1 <= col <= len(headers) for col in col_ids)
                    or len(set(col_ids)) != len(col_ids)):
                raise ValueError(f"{source['name']} · {name} 的已确认文字列无效")
            for row, values in enumerate(rows, start=header_row + 1):
                if not any(value is not None and value != "" for value in values):
                    continue
                fields = raw_fields(values, columns)
                identity = record_key(headers, values, kind) if kind != "text" else None
                yield {"source": f"S{number}", "file": source["name"], "sheet": name, "row": row, "kind": kind,
                       "record_type": level_for(kind, headers, values), "text": "\n".join(field["text"] for field in fields),
                       "fields": fields, "platform": identity[0] if identity else "",
                       "post_id": identity[1] if identity else "",
                       "comment_id": identity[2] if identity and kind == "comment" else ""}
    checked_path(source)


def prepare(args):
    intake, dictionary, intake_digest = intake_config(args.intake)
    count = 0
    with output_directory(args.output) as staging:
        dictionary_data = load_taxonomy(dictionary, allow_parent=args.allow_parent)
        checked_path(intake["taxonomy"])
        dictionary_output = staging / "dictionary.json"
        records_output = staging / "records.jsonl"
        save_json(dictionary_output, dictionary_data)
        with records_output.open("w", encoding="utf-8", newline="\n") as stream:
            for number, source in enumerate(intake["sources"], start=1):
                for record in source_records(source, number):
                    count += 1
                    stream.write(json.dumps({"id": count, **record}, ensure_ascii=False) + "\n")
        if not count:
            raise ValueError("本轮确认范围内没有数据记录")
        if file_digest(args.intake) != intake_digest:
            raise ValueError("本轮弹窗配置已变化，请重新准备")
        save_json(staging / "manifest.json", {
            "intake_sha256": intake_digest, "dictionary_sha256": file_digest(dictionary_output),
            "records_sha256": file_digest(records_output), "count": count,
        })
    return {"status": "prepared", "records": count, "output": str(args.output.resolve())}


def prepared_inputs(intake_digest, prepared):
    manifest = read_json(prepared / "manifest.json")
    dictionary = prepared / "dictionary.json"
    records = prepared / "records.jsonl"
    if (manifest["intake_sha256"] != intake_digest or manifest["dictionary_sha256"] != file_digest(dictionary)
            or manifest["records_sha256"] != file_digest(records)):
        raise ValueError("打标文件与本轮准备记录不一致，请使用原始准备目录或重新准备本轮。")
    rows = {row["id"]: row for row in iter_jsonl(records)}
    if len(rows) != manifest["count"]:
        raise ValueError("本轮准备的记录编号有重复或缺失")
    return read_json(dictionary), rows


def check_note(value, identifier):
    if not isinstance(value, str) or len(value) > 32767 or any(ord(ch) in BAD_XML for ch in value):
        raise ValueError(f"第 {identifier} 条记录的备注不能写入 Excel")
    return value.strip()


def valid_result(value, record, entries):
    identifier = record["id"]
    status = value.get("status", "done")
    if status not in {"done", *STATUS_TEXT}:
        raise ValueError(f"第 {identifier} 条记录的状态无效")
    note = check_note(value.get("note", ""), identifier)
    if status == "review" and not note:
        raise ValueError(f"第 {identifier} 条记录待复核，请填写原因")
    matches = value.get("matches", [] if status != "done" else None)
    if not isinstance(matches, list) or (status != "done" and matches):
        raise ValueError(f"第 {identifier} 条记录的命中列表与状态不符")
    seen = set()
    for match in matches:
        if not isinstance(match, dict):
            raise ValueError(f"第 {identifier} 条记录含无效命中")
        code, quote = match.get("code"), match.get("evidence")
        if not isinstance(code, str) or code not in entries or code in seen:
            raise ValueError(f"第 {identifier} 条记录含未知或重复的标签编码：{code}")
        if (not isinstance(quote, str) or not quote.strip() or
                not any(quote in field["text"] for field in record["fields"])):
            raise ValueError(f"第 {identifier} 条记录的证据必须逐字来自本条同一原文字段")
        seen.add(code)
    return {"status": status, "matches": matches, "note": note}


def checked_results(paths, records, entries, allow_partial):
    results = {}
    for path in paths:
        for value in iter_jsonl(path):
            identifier = value.get("id")
            if type(identifier) is not int or identifier not in records or identifier in results:
                raise ValueError(f"{path.name} 含不属于本轮或重复的记录编号：{identifier}")
            results[identifier] = valid_result(value, records[identifier], entries)
    missing = records.keys() - results.keys()
    unfinished = sum(result["status"] in {"pending", "failed"} for result in results.values())
    if (missing or unfinished) and not allow_partial:
        raise ValueError(f"还有 {len(missing)} 条缺少结果、{unfinished} 条待打标或失败。继续处理，或显式导出未完成记录。")
    for identifier in missing:
        results[identifier] = {"status": "pending", "matches": [], "note": "本轮尚未提供结果"}
    return results


def scored(result, entries):
    if result["status"] != "done":
        return STATUS_TEXT[result["status"]], None
    paths = [" / ".join(entries[item["code"]]["path"]) for item in result["matches"]]
    label = "\n".join(paths)
    if len(label) > 32767:
        raise ValueError("单条记录的标签路径超出 Excel 单元格容量")
    return (4, label) if paths else (0, None)


def literal(cell, value):
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def write_labels(sheet, row, columns, values):
    for column, value in zip(columns, values):
        if column is not None:
            literal(sheet.cell(row, column), value)
    if values[1] and columns[1] is not None:
        cell = sheet.cell(row, columns[1])
        if not cell.alignment.wrap_text:
            alignment = copy(cell.alignment)
            alignment.wrap_text = True
            cell.alignment = alignment


def header_columns(sheet, row, kind, add):
    cells = list(sheet[row])
    positions = defaultdict(list)
    for cell in cells:
        if cell.value is not None:
            positions[str(cell.value).strip()].append(cell.column)
    next_col = sheet.max_column + 1
    columns = []
    for name, width in zip(TAG_COLUMNS[kind], (19, 58)):
        matches = positions[name]
        if len(matches) > 1:
            raise ValueError(f"{sheet.title} 有多个同名的「{name}」输出列，请先保留一个可回填列")
        column = matches[0] if matches else None
        if column is None and add:
            if next_col > 16384:
                raise ValueError(f"{sheet.title} 已达到 Excel 的列数上限，无法添加打标字段")
            cell = sheet.cell(row, next_col)
            literal(cell, name)
            if cells:
                cell.font = copy(cells[-1].font)
                cell.fill = copy(cells[-1].fill)
                cell.alignment = copy(cells[-1].alignment)
                cell.border = copy(cells[-1].border)
            sheet.column_dimensions[get_column_letter(next_col)].width = width
            column = next_col
            next_col += 1
        columns.append(column)
    return columns


def unique_name(existing, name, limit):
    candidate, index = name[:limit], 2
    while candidate.casefold() in existing:
        suffix = f"_{index}"
        candidate = name[:limit - len(suffix)] + suffix
        index += 1
    existing.add(candidate.casefold())
    return candidate


def evidence_rows(record, result, entries):
    section = (record["id"], record["sheet"], record["row"], record["record_type"],
               record["platform"], record["post_id"], record["comment_id"])
    state = STATUS_TEXT.get(result["status"], "已打标")
    for match in result["matches"]:
        quote = match["evidence"]
        field = next(field for field in record["fields"] if quote in field["text"])
        path = " / ".join(entries[match["code"]]["path"])
        yield (*section, state, match["code"], path, field["label"], field["column"], quote, result["note"])
    if not result["matches"] and (result["status"] != "done" or result["note"]):
        yield (*section, state, "", "", "", "", "", result["note"])


def write_evidence(workbook, rows):
    names = {name.casefold() for name in workbook.sheetnames}
    header = ("记录编号", "工作表", "原始行号", "记录类型", "平台", "帖子ID", "评论ID", "状态",
              "标签编码", "标签路径", "证据字段", "原始列号", "逐字证据", "备注或复核原因")
    def new_sheet():
        sheet = workbook.create_sheet(unique_name(names, "打标依据", 31))
        sheet.append(header)
        sheet.freeze_panes = "A2"
        for column, width in (("J", 48), ("M", 60), ("N", 42)):
            sheet.column_dimensions[column].width = width
        return sheet

    sheet = new_sheet()
    row = 2
    for values in rows:
        if row > 1048576:
            sheet.auto_filter.ref = f"A1:N{row - 1}"
            sheet = new_sheet()
            row = 2
        for column, value in enumerate(values, start=1):
            literal(sheet.cell(row, column), value)
        row += 1
    sheet.auto_filter.ref = f"A1:N{row - 1}"


def post_labels(records, results, entries):
    joined, conflicts = {}, set()
    for record in records.values():
        if record["kind"] != "post" or not record["platform"] or not record["post_id"]:
            continue
        key = record["platform"], record["post_id"]
        value = scored(results[record["id"]], entries)
        if key in joined and joined[key] != value:
            conflicts.add(key)
        else:
            joined[key] = value
    for key in conflicts:
        del joined[key]
    return joined, len(conflicts)


def write_output(source, rows, results, entries, posts, output):
    path = checked_path(source)
    with closing(load_workbook(path, data_only=False, keep_links=True)) as workbook:
        table_columns = {}
        for table in source["tables"]:
            sheet = workbook[table["sheet"]]
            main = header_columns(sheet, table["header_row"], table["kind"], add=True)
            mirror = header_columns(sheet, table["header_row"], "post", add=False) if table["kind"] == "comment" else None
            table_columns[sheet.title] = main, mirror
        for record in rows:
            sheet = workbook[record["sheet"]]
            result = results[record["id"]]
            main, mirror = table_columns[sheet.title]
            write_labels(sheet, record["row"], main, scored(result, entries))
            key = record["platform"], record["post_id"]
            if mirror and key in posts:
                write_labels(sheet, record["row"], mirror, posts[key])
        write_evidence(workbook, (evidence for record in rows for evidence in evidence_rows(record, results[record["id"]], entries)))
        checked_path(source)
        workbook.save(output)


def export(args):
    intake, _, intake_digest = intake_config(args.intake)
    taxonomy, records = prepared_inputs(intake_digest, args.prepared)
    entries = taxonomy["entries"]
    results = checked_results(args.results, records, entries, args.allow_partial)
    posts, conflicts = post_labels(records, results, entries)
    per_source = defaultdict(list)
    totals = defaultdict(Counter)
    for record in records.values():
        per_source[record["source"]].append(record)
        result = results[record["id"]]
        status = result["status"]
        if status == "done":
            status = "matched" if result["matches"] else "unmatched"
        totals[record["record_type"]][status] += 1
    exports, names = [], set()
    with output_directory(args.output) as staging:
        for number, source in enumerate(intake["sources"], start=1):
            source_rows = per_source[f"S{number}"]
            output = unique_name(names, Path(source["name"]).stem + "_已打标", 180) + ".xlsx"
            write_output(source, source_rows, results, entries, posts, staging / output)
            exports.append({"file": output, "source": source["name"], "records": len(source_rows)})
        summary = {
            "source_records": len(records), "files": exports, "post_key_conflicts": conflicts,
            "counts": {kind: {status: counts[status] for status in STATUS_COUNTS} for kind, counts in totals.items()},
        }
        save_json(staging / "打标汇总.json", summary)
    return {"status": "exported", "output": str(args.output.resolve()), **summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("prepare", help="按确认范围生成字典 JSON 和记录 JSONL")
    start.add_argument("--intake", required=True, type=Path)
    start.add_argument("--output", required=True, type=Path)
    start.add_argument("--allow-parent", action="store_true", help="字典或用户明确允许时，启用一级与二级编码")
    finish = commands.add_parser("export", help="校验逐条结果并另存工作簿")
    finish.add_argument("--intake", required=True, type=Path)
    finish.add_argument("--prepared", required=True, type=Path)
    finish.add_argument("--results", action="append", required=True, type=Path)
    finish.add_argument("--output", required=True, type=Path)
    finish.add_argument("--allow-partial", action="store_true", help="明确导出尚未完成的记录状态")
    args = parser.parse_args()
    try:
        outcome = (prepare if args.action == "prepare" else export)(args)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"打标工具出错：{exc}\n")
    print(json.dumps(outcome, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
