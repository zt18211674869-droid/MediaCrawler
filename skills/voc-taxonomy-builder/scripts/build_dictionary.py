"""将已编写的三级标签及判读规则生成与 V0.9 模板兼容的 Excel。"""

import argparse
import hashlib
import json
import math
import re
import unicodedata
from collections import defaultdict
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from intake_receipt import require_dialog_submission, sampling_size


LEAF_COLUMNS = (
    ("level1_code", "一级编码", 12), ("level1", "一级维度", 20),
    ("level1_definition", "一级定义", 42), ("level2_code", "二级编码", 12),
    ("level2", "二级模块", 22), ("level2_definition", "二级定义", 38),
    ("code", "三级编码", 13), ("name", "三级监测指标", 26),
    ("definition", "三级定义", 44), ("positive", "正向判定定义", 36),
    ("positive_example", "正向表达示例（模拟）", 38), ("negative", "负向判定定义", 36),
    ("negative_example", "负向表达示例（模拟）", 38), ("boundary", "排除/易混淆边界", 50),
    ("benchmark", "对应测试/Benchmark", 25), ("status", "状态", 20),
    ("neutral_criteria", "中性描述与期待判定", 46),
)
OVERVIEW_COLUMNS = (
    *LEAF_COLUMNS[:4], ("level2", "二级功能模块", 22), LEAF_COLUMNS[5],
    ("count", "三级数量", 14), ("children", "三级监测议题（名称列表）", 44),
    ("status", "状态", 26),
)
TABLES = {
    "rules": ("03_打标与统计规则", (
        ("category", "规则类别", 20), ("name", "规则名称", 30), ("rule", "执行要求", 84))),
    "changes": ("04_修订对照", (
        ("code", "对象／编码", 22), ("field", "字段", 24), ("before", "修改前", 44),
        ("after", "修改后", 44), ("reason", "修改原因", 48))),
    "evidence": ("05_议题证据", (
        ("code", "三级编码", 14), ("source_id", "原声定位", 32), ("quote", "逐字原声", 68),
        ("context", "主帖上下文标识", 30), ("author", "作者标识", 26), ("kind", "证据类型", 24))),
    "calibration": ("06_试标复核", (
        ("source_id", "样本定位", 32), ("quote", "逐字原文", 68), ("expected", "参考判定", 28),
        ("actual", "试标结果", 28), ("decision", "复核结论及理由", 56))),
}
OPTIONAL = {"benchmark", "before", "after", "context", "author"}
ALIGNMENT = Alignment(vertical="center", wrap_text=True)
HEADER_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="244664")


def field_text(record, key, location):
    value = record.get(key, "")
    if not isinstance(value, str) or (key not in OPTIONAL and not value.strip()):
        raise ValueError(f"{location} 的 {key} 需要填写文本")
    if ILLEGAL_CHARACTERS_RE.search(value):
        raise ValueError(f"{location} 的 {key} 含 Excel 无法保存的控制字符")
    return value if key == "quote" else value.strip()


def read_rows(data, key, columns, required=False):
    entries = data.get(key, [])
    if not isinstance(entries, list) or (required and not entries):
        raise ValueError(f"{key} 需要填写非空数组" if required else f"{key} 应为数组")
    rows = []
    for index, entry in enumerate(entries, start=1):
        location = f"{key} 第 {index} 条"
        if not isinstance(entry, dict):
            raise ValueError(f"{location} 应为对象")
        rows.append({field: field_text(entry, field, location) for field, _, _ in columns})
    return rows


def group_leaves(leaves):
    if len(leaves) > 300:
        raise ValueError("应用导入上限为 300 个三级条目，包含模块级其他")
    groups = defaultdict(list)
    codes, parents, names = set(), {}, {}
    for item in leaves:
        l1, l2, code = item["level1_code"], item["level2_code"], item["code"]
        if (not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", code)
                or l2 != code.rpartition(".")[0] or l1 != l2.rpartition(".")[0]):
            raise ValueError(f"编码层级不匹配：{l1} / {l2} / {code}")
        if code in codes:
            raise ValueError(f"三级编码重复：{code}")
        codes.add(code)
        for parent, name, definition in ((l1, item["level1"], item["level1_definition"]),
                                          (l2, item["level2"], item["level2_definition"])):
            if parents.setdefault(parent, (name, definition)) != (name, definition):
                raise ValueError(f"父级 {parent} 的名称或定义不一致")
        for path, path_code in (((item["level1"],), l1), ((l1, item["level2"]), l2),
                                ((l2, item["name"]), code)):
            if names.setdefault(path, path_code) != path_code:
                raise ValueError(f"同一级的名称路径重复：{path}")
        if code.endswith(".99") != (item["name"] == "其他"):
            raise ValueError(f"{code} 的 .99 编码与「其他」名称须对应")
        groups[l2].append(item)
    for l2, children in groups.items():
        if f"{l2}.99" not in codes or len(children) < 2:
            raise ValueError(f"模块 {l2} 需要一个 .99 其他和至少一个专属三级")
    return groups, codes


def check_reference_tables(tables, codes):
    for item in tables["evidence"]:
        if item["code"] not in codes:
            raise ValueError(f"议题证据引用了未知三级编码 {item['code']}")
    for item in tables["calibration"]:
        for key in ("expected", "actual"):
            value = item[key]
            if value in {"无匹配", "待复核"}:
                continue
            selections = [code.strip() for code in re.split("[,，]", value)]
            if any(code not in codes for code in selections) or len(set(selections)) != len(selections):
                raise ValueError(f"{item['source_id']} 的 {key} 包含未知或重复编码：{value}")


def put(cell, value):
    if isinstance(value, str) and len(value) > 32767:
        raise ValueError(f"{cell.parent.title}!{cell.coordinate} 超过 Excel 单元格长度限制")
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"  # 逐字保存以等号开头的引文，以及可能被 Excel 识别为错误值的文字。
    cell.alignment = ALIGNMENT


def band(sheet, row, start, end, title):
    if end > start:
        sheet.merge_cells(start_row=row, start_column=start, end_row=row, end_column=end)
    cell = sheet.cell(row, start)
    put(cell, title)
    cell.font = Font(name="Microsoft YaHei", size=12 if row == 1 else 10, bold=True, color="173852")
    cell.fill = PatternFill("solid", fgColor="DCEBF4")


def line_count(value, width):
    lines = str(value).split("\n")
    return sum(max(1, math.ceil(sum(2 if unicodedata.east_asian_width(char) in "FW" else 1
                                    for char in line) / (width - 2))) for line in lines)


def write_table(sheet, columns, records, header_row, freeze):
    for index, (_, label, width) in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
        cell = sheet.cell(header_row, index)
        put(cell, label)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
    sheet.row_dimensions[header_row].height = 27
    for row_number, record in enumerate(records, header_row + 1):
        height_lines = 1
        for index, (key, _, width) in enumerate(columns, start=1):
            cell = sheet.cell(row_number, index)
            put(cell, record[key])
            if key in {"level1_code", "level2_code", "code", "source_id"}:
                cell.number_format = "@"
            height_lines = max(height_lines, line_count(record[key], width))
        sheet.row_dimensions[row_number].height = min(409, 16 * height_lines + 4)
    sheet.freeze_panes = freeze
    sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(columns))}{sheet.max_row}"
    sheet.sheet_view.showGridLines = False


def build(data):
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层应为对象")
    title, version, scope = [field_text(data, key, "字典") for key in ("title", "version", "scope")]
    leaves = read_rows(data, "leaves", LEAF_COLUMNS, required=True)
    groups, codes = group_leaves(leaves)
    tables = {key: read_rows(data, key, columns, required=key == "rules")
              for key, (_, columns) in TABLES.items()}
    check_reference_tables(tables, codes)

    book = Workbook()
    main = book.active
    main.title = "01_三级指标字典"
    top_count = len({item["level1_code"] for item in leaves})
    totals = f"{top_count} 个一级、{len(groups)} 个二级、{len(leaves)} 个三级（含 {len(groups)} 个其他）"
    for row, value in enumerate((title, f"{version} · {totals}", scope), 1):
        band(main, row, 1, 17, value)
        main.row_dimensions[row].height = max(23, min(409, line_count(value, 140) * 17 + 5))
    for start, end, label in ((1, 3, "一级维度"), (4, 6, "二级模块"), (7, 9, "三级指标"),
                              (10, 11, "正向判定与示例"), (12, 13, "负向判定与示例"),
                              (14, 16, "适用边界与评测"), (17, 17, "描述与期待")):
        band(main, 4, start, end, label)
    write_table(main, LEAF_COLUMNS, leaves, 5, "B6")

    overview = book.create_sheet("02_分类总览")
    band(overview, 1, 1, 9, f"{title} · 分类总览")
    band(overview, 2, 1, 9, version)
    for column, value in ((1, "一级维度数"), (2, top_count), (4, "二级模块数"),
                          (5, len(groups)), (7, "三级条目数（含其他）"), (8, len(leaves))):
        put(overview.cell(4, column), value)
    overview.row_dimensions[4].height = 32
    modules = []
    for children in groups.values():
        names = "\n".join(f"{item['code']} {item['name']}" for item in children)
        statuses = "、".join(dict.fromkeys(item["status"] for item in children))
        modules.append({**children[0], "count": len(children), "children": names, "status": statuses})
    write_table(overview, OVERVIEW_COLUMNS, modules, 7, "B8")
    for key, (sheet_name, columns) in TABLES.items():
        if tables[key]:
            sheet = book.create_sheet(sheet_name)
            band(sheet, 1, 1, len(columns), f"{sheet_name[3:]} · {version}")
            write_table(sheet, columns, tables[key], 4, "A5")
    return book


def sampling_rule(intake, manifest):
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError("请先运行 prepare_batches.py 准备本轮样本和批次，再通过 --manifest 提交清单。")
    choice = sampling_size(intake)
    if manifest.get("sample_size") != choice:
        raise ValueError("抽样清单与弹窗选中的资料用量不一致。")
    keys = ("source_records", "unique_records", "included_records", "discovery_records",
            "validation_records", "batch_count")
    if any(type(manifest.get(key)) is not int or manifest[key] < 0 for key in keys):
        raise ValueError("抽样清单缺少有效的条数。")
    source, unique, included, discovery, validation, batches = (manifest[key] for key in keys)
    expected = source if choice == "all" else min(choice, unique)
    if not 0 < unique <= source or included != expected or discovery < 1 or discovery + validation != included or batches < 1:
        raise ValueError("抽样清单的条数与本轮选择不一致。")
    method = "按批使用全部资料" if choice == "all" else f"去重后分层随机抽取最多 {choice} 条"
    holdout = f"另留出 {validation} 条供试标。" if validation else "规则待独立样本校准。"
    rule = (f"{method}。本轮有 {source} 条可用记录，其中 {unique} 条为去重后的文字。"
            f"纳入 {included} 条，分为 {batches} 批。用 {discovery} 条提炼议题。" + holdout)
    return {"category": "构建设置", "name": "资料用量和批次", "rule": rule}


def apply_intake(draft, intake, manifest=None):
    """把用户确认的建标范围写入规则页，供后续打标时复核。"""
    require_dialog_submission(intake)
    if not isinstance(draft, dict):
        raise ValueError("草案应为 JSON 对象")
    axes = {"auto": "按研究目标和材料建议", "function": "按产品功能",
            "experience": "按体验维度", "custom": "按用户指定框架"}
    mode, axis = intake.get("mode"), intake.get("axis")
    if mode not in ("brief", "data") or axis not in axes:
        raise ValueError("构建设置中的数据模式或一级划分无效")
    requirements = intake.get("requirements", "")
    if not isinstance(requirements, str) or ((mode == "brief" or axis == "custom") and not requirements.strip()):
        raise ValueError("请在构建设置中填写研究要求")
    rules = draft.get("rules")
    if not isinstance(rules, list) or not rules:
        raise ValueError("草案需要填写本项目的打标规则")
    ranges = []
    if mode == "data":
        if intake.get("mapping_version") != 1:
            raise ValueError("请在弹窗中勾选用来生成标签的文字，再点击「开始构建」。")
        sources = intake.get("sources", [])
        pasted_text = intake.get("pasted_text", "")
        if not isinstance(sources, list) or not all(isinstance(src, dict) for src in sources) or not isinstance(pasted_text, str):
            raise ValueError("构建设置中的原声来源格式有误")
        names = []
        for index, source in enumerate(sources, start=1):
            name = field_text(source, "name", "数据源")
            names.append(name)
            if not source.get("tables"):
                raise ValueError(f"{name} 还没选好用来生成标签的工作表和文字")
            for table in source["tables"]:
                if not table.get("columns"):
                    raise ValueError(f"{name} 还没勾选用来生成标签的文字")
                labels = [f"{col['label']}（{col['id']}）" if col["label"] != col["id"] else col["label"]
                          for col in table["columns"]]
                reference_labels = [f"{col['label']}（{col['id']}）" if col["label"] != col["id"] else col["label"]
                                    for col in table.get("references", [])]
                rule = "从" + "、".join(labels) + "提炼标签。"
                if reference_labels:
                    rule += "补充背景包括" + "、".join(reference_labels) + "。"
                ranges.append({"category": "分析范围", "name": f"S{index} · {name} / {table['label']}",
                               "rule": f"{table['kind']}。" + rule})
        if pasted_text.strip():
            names.append("本轮粘贴的原声")
            ranges.append({"category": "分析范围", "name": "本轮粘贴", "rule": "从粘贴的文字提炼标签。"})
        if not names:
            raise ValueError("基于数据构建需要有已确认的原声来源")
        basis = "基于用户确认的材料构建。" + "、".join(names)
    else:
        if draft.get("evidence"):
            raise ValueError("按要求直接构建时，请将模拟材料放在试标页；议题证据页用于真实原声")
        basis = "按用户要求构建候选字典，待原声校准。"
    settings_rows = [
        {"category": "构建设置", "name": "构建依据", "rule": basis},
        {"category": "构建设置", "name": "一级划分", "rule": axes[axis]},
    ]
    if mode == "data" and ("sample_size" in intake or manifest is not None):
        settings_rows.append(sampling_rule(intake, manifest))
    if requirements:
        settings_rows.append({"category": "构建设置", "name": "用户要求", "rule": requirements})
    return {**draft, "rules": [*settings_rows, *ranges, *rules]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="UTF-8 JSON 字典草案")
    parser.add_argument("output", type=Path, help="新的 .xlsx 路径")
    parser.add_argument("--intake", type=Path, required=True, help="本轮弹窗提交的 JSON 构建设置")
    parser.add_argument("--manifest", type=Path, help="prepare_batches.py 生成的本轮批次清单")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".xlsx":
        parser.error("输出文件需要 .xlsx 扩展名")
    try:
        data = json.loads(args.input.read_text(encoding="utf-8-sig"))
        intake_bytes = args.intake.read_bytes()
        intake = json.loads(intake_bytes.decode("utf-8-sig"))
        manifest = None
        if args.manifest:
            manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
            if not isinstance(manifest, dict) or manifest.get("intake_sha256") != hashlib.sha256(intake_bytes).hexdigest():
                raise ValueError("批次清单来自另一份构建设置，请使用本轮清单。")
        data = apply_intake(data, intake, manifest)
        book = build(data)
        buffer = BytesIO()
        book.save(buffer)
        with args.output.open("xb") as handle:
            try:
                handle.write(buffer.getbuffer())
                handle.flush()
            except OSError:
                handle.close()
                args.output.unlink()
                raise
    except FileExistsError:
        parser.exit(1, f"文件已存在，请使用新文件名：{args.output}\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"生成失败：{exc}\n")
    print(args.output)


if __name__ == "__main__":
    main()
