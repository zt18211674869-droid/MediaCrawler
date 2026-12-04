"""Read labeling dictionaries and preview text columns in local XLSX files."""

import re
import unicodedata
from contextlib import closing
from itertools import chain, islice
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException


DICTIONARY_SHEET = "01_三级指标字典"
DICTIONARY_FIELDS = {
    "level1_code": ("一级编码",),
    "level1_name": ("一级维度", "一级标签"),
    "level1_definition": ("一级定义",),
    "level2_code": ("二级编码",),
    "level2_name": ("二级模块", "二级标签"),
    "level2_definition": ("二级定义",),
    "code": ("三级编码", "标签编码"),
    "name": ("三级监测指标", "三级标签"),
    "definition": ("三级定义", "标签定义"),
    "positive": ("正向判定定义",),
    "positive_example": ("正向表达示例（模拟）",),
    "negative": ("负向判定定义",),
    "negative_example": ("负向表达示例（模拟）",),
    "boundary": ("排除/易混淆边界", "适用边界"),
    "benchmark": ("对应测试/Benchmark",),
    "status": ("状态",),
    "neutral_criteria": ("中性描述与期待判定",),
}
REQUIRED_FIELDS = {"level1_code", "level1_name", "level2_code", "level2_name", "code", "name", "definition"}
POST_ID = {"帖子id", "作品id", "主帖id", "postid", "noteid", "awemeid"}
COMMENT_ID = {"评论id", "回复id", "commentid", "replyid"}
COMMENT_TEXT = {"评论正文", "评论或回复原文", "评论原文", "评论内容", "回复原文", "回复内容",
                "comment", "commenttext", "commentcontent", "replytext"}
POST_TEXT = {"帖子标题", "帖子正文", "帖子正文或搜索摘要", "正文或摘要", "主帖正文", "主帖标题",
             "帖子摘要", "搜索摘要", "帖子内容", "主帖内容", "作品正文", "作品标题", "原帖正文"}
GENERIC_TEXT = {"标题", "正文", "原文", "文本", "内容", "详细内容", "详细描述", "详情", "用户原声", "原声",
                "反馈", "用户反馈", "反馈原文", "反馈内容", "客户反馈", "客户陈述", "客户描述",
                "问题描述", "问题原文", "工单描述", "评价内容", "用户评价",
                "意见建议", "投诉内容", "开放回答", "回答内容", "访谈原话", "评估", "评语", "评估意见",
                "text", "title", "body", "content", "description", "feedback", "review", "assessment"}
PARENT_TEXT = POST_TEXT | {"所属主帖", "原帖标题", "原帖内容", "原帖或主帖", "父评论", "父评论正文",
                           "父评论内容", "父评论原文", "上下文", "帖子或主帖标题"}
CONTROL_HEADER = {"评论或回复", "评论类型", "回复类型", "评论层级", "层级", "反馈类型", "数据类型", "状态"}
META_HEADER = re.compile(
    r"作者|昵称|用户id|评论者|发布者|粉丝|相关性|命中标签|打标状态|点赞|互动|命中关键词|日期$|时间$|时间戳"
    r"|排序|来源|编号$|序号$|编码$|链接|网址|账号|身份证|电话|邮箱|姓名|渠道|所属|^id$|id$"
    r"|平台$|类别$|评分|分数|等级|^url$|^name$|^score$|^rating$|^date$|^status$"
)
IGNORED_SHEET = re.compile(
    r"^(?:(?:\d{2}_)?(?:三级指标字典|修订对照|议题证据|判读补充|(?:V\d+)?本轮修订|打标与统计规则)"
    r"|(?:口径说明|概览|分类总览|统计(?:概览|汇总)?|打标依据|打标统计|任务记录|"
    r"主帖作者|帖子作者|作者(?:信息|资料|主页)?)(?:[ -]\d+)?)$"
)
HEADER_HINT = re.compile(r"编号|名称|标题|正文|内容|日期|时间|平台|评估|备注|原因|问题|意见|描述|详情|工单|id$")
PUNCTUATED_HEADER = re.compile(r"[。！？；.!?\n]")
QUESTION_HEADER = re.compile(r"[？?]$|^(?:请|是否|为什么|如何|哪|什么|您对|你对|您会|你会)")
RATING_VALUE = re.compile(r"[+-]?\d+(?:\.\d+)?\s*(?:%|分|星|级|/\s*\d+)?")


def cell_text(value):
    return "" if value is None else str(value).strip()


def normalized_header(value):
    return re.sub(r"[\s_\-]+", "", unicodedata.normalize("NFKC", cell_text(value))).casefold()


def workbook(path):
    path = Path(path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError("请选择 .xlsx 工作簿。")
    try:
        return load_workbook(path, read_only=True, data_only=True, keep_links=False)
    except (BadZipFile, InvalidFileException, KeyError, SyntaxError, ValueError) as error:
        raise ValueError(f"无法读取「{path.name}」，请用 Excel 打开并另存为 .xlsx。") from error


def dictionary_columns(row):
    header = [normalized_header(value) for value in row]
    fields = {}
    for field, aliases in DICTIONARY_FIELDS.items():
        expected = {normalized_header(alias) for alias in aliases}
        hits = [index for index, name in enumerate(header) if name in expected]
        if len(hits) > 1:
            return None
        if hits:
            fields[field] = hits[0]
    return fields if REQUIRED_FIELDS <= fields.keys() else None


def find_dictionary(book):
    if DICTIONARY_SHEET in book.sheetnames:
        sheet = book[DICTIONARY_SHEET]
        header, = sheet.iter_rows(min_row=5, max_row=5, values_only=True)
        fields = dictionary_columns(header)
        if not fields:
            raise ValueError("请保留「01_三级指标字典」第 5 行的层级编码、层级名称和三级定义。")
        return sheet, 5, fields
    found = []
    for sheet in book.worksheets:
        for number, row in enumerate(sheet.iter_rows(max_row=12, values_only=True), start=1):
            fields = dictionary_columns(row)
            if fields:
                found.append((sheet, number, fields))
                break
    if len(found) != 1:
        raise ValueError("请提供一张可明确读取的三级字典表，含三级编码、各级名称和三级定义。")
    return found[0]


def dictionary_leaves(sheet, header, columns):
    parents = {}
    leaves = {}
    for number, row in enumerate(sheet.iter_rows(min_row=header + 1, max_col=max(columns.values()) + 1,
                                                  values_only=True), start=header + 1):
        fields = {field: cell_text(row[index]) for field, index in columns.items()}
        if not any(fields.values()):
            continue
        first, second, code = (fields[field] for field in ("level1_code", "level2_code", "code"))
        if len({first, second, code}) != 3 or code in leaves or not all(fields[field] for field in REQUIRED_FIELDS):
            raise ValueError(f"字典第 {number} 行存在重复编码或缺少必填定义。")
        path = [fields["level1_name"], fields["level2_name"], fields["name"]]
        for level, (key, parent_code) in enumerate(((first, ""), (second, first)), start=1):
            parent = {"path": path[:level], "definition": fields.get(f"level{level}_definition", ""),
                      "parent_code": parent_code}
            if parents.setdefault(key, parent) != parent:
                raise ValueError(f"字典第 {number} 行的编码 {key} 对应了不同的层级、名称、定义或父级。")
        leaves[code] = {**fields, "path": path}
    if not leaves:
        raise ValueError("字典中没有可用的三级标签。")
    if reused := parents.keys() & leaves.keys():
        raise ValueError("同一编码出现在父级和三级：" + "、".join(sorted(reused)))
    return leaves, parents


def dictionary_rules(book):
    names = [name for name in book.sheetnames if name in {"03_打标与统计规则", "打标与统计规则", "打标规则"}
             or re.fullmatch(r"\d{2}_.*判读补充", name)]
    rules = []
    for name in names:
        for row in book[name].values:
            parts = list(dict.fromkeys(cell_text(value) for value in row if cell_text(value)))
            if parts:
                rules.append(" · ".join(parts))
    return rules


def load_taxonomy(path, *, allow_parent=False):
    """Load assignable codes, paths and rules from one labeling dictionary."""
    with closing(workbook(path)) as book:
        sheet, header, columns = find_dictionary(book)
        leaves, parents = dictionary_leaves(sheet, header, columns)
        rules = dictionary_rules(book)
        heading = [cell_text(row[0]) for row in sheet.iter_rows(min_row=1, max_row=min(3, header - 1),
                                                               max_col=1, values_only=True)] if header > 1 else []
        title = next((line for line in heading if line), Path(path).stem)
        if len(heading) > 1 and heading[1]:
            rules.insert(0, heading[1])
        return {"entries": {**parents, **leaves} if allow_parent else leaves, "parents": parents, "rules": rules,
                "leaf_only": not allow_parent, "title": title, "leaf_count": len(leaves)}


def _kind(sheet_name, headers):
    keys = set(headers)
    if keys & COMMENT_TEXT or (keys & COMMENT_ID and keys & POST_ID) or re.match(r"^评论(?:与回复|明细|数据|表)?(?:[ -]\d+)?$", sheet_name):
        return "comment"
    if keys & POST_TEXT or (keys & POST_ID and keys & GENERIC_TEXT) or re.match(r"^(?:主帖|帖子)(?:明细|数据|表)?(?:[ -]\d+)?$", sheet_name):
        return "post"
    return "text"


def _header(rows):
    best = None
    for number, row in enumerate(rows, start=1):
        labels = [cell_text(value) for value in row if isinstance(value, str) and cell_text(value)]
        if not labels or any(len(label) > 100 for label in labels):
            continue
        keys = {normalized_header(item) for item in labels}
        if len(labels) > 1 and len(keys) == 1:
            continue
        known = keys & (POST_ID | COMMENT_ID | POST_TEXT | COMMENT_TEXT | GENERIC_TEXT)
        questions = sum(bool(QUESTION_HEADER.search(label)) for label in labels)
        if not known and not questions and all(PUNCTUATED_HEADER.search(item) for item in labels):
            continue
        if not known and not questions and len(labels) == 1 and len(row) > 1 and not HEADER_HINT.search(labels[0]):
            continue
        hints = sum(bool(HEADER_HINT.search(label)) for label in keys)
        score = (len(known), hints + questions, min(len(labels), 2),
                 -sum(bool(PUNCTUATED_HEADER.search(label)) for label in labels))
        if best is None or score > best[0]:
            best = (score, number, row)
    return best[1:] if best else (0, ())


def _usable_text(value):
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return bool(stripped and any(character.isalpha() for character in stripped)
                and not RATING_VALUE.fullmatch(stripped)
                and not re.fullmatch(r"(?:https?://|www\.)\S+", stripped, flags=re.IGNORECASE))


def _columns(row, preview, kind):
    columns = []
    for index, label in enumerate(row, start=1):
        name = cell_text(label) or f"第 {index} 列"
        key = normalized_header(label)
        values = preview[index - 1]
        if kind == "comment":
            is_source = key in COMMENT_TEXT
            metadata = not is_source and (key in PARENT_TEXT or bool(META_HEADER.search(key)))
        else:
            is_source = key in (POST_TEXT | GENERIC_TEXT) and key not in COMMENT_TEXT
            metadata = not is_source and not QUESTION_HEADER.search(name) and bool(META_HEADER.search(key))
        if kind == "post":
            is_source = key in POST_TEXT or key in {"标题", "正文", "正文或摘要", "原文", "title", "body", "text", "content"}
        metadata = metadata or key in CONTROL_HEADER
        has_words = any(_usable_text(value) for value in values)
        selectable = not metadata and (has_words or (is_source and kind in {"post", "comment"}))
        columns.append({"id": index, "label": name, "selectable": selectable, "suggested": selectable and is_source,
                        "samples": values[:3]})
    return columns


def _preview(rows, headers, kind):
    samples = [[] for _ in headers]
    first_text = [None for _ in headers]
    id_columns = {index for index, header in enumerate(headers) if header in (POST_ID | COMMENT_ID)}
    nonempty = False
    for number, values in enumerate(rows, start=1):
        for index, value in enumerate(values[:len(headers)]):
            if value is None or cell_text(value) == "":
                continue
            display = cell_text(value)
            display = display[:110] + ("…" if len(display) > 110 else "")
            if len(samples[index]) < 3 and display not in samples[index]:
                samples[index].append(display)
            has_text = _usable_text(value)
            if has_text and first_text[index] is None:
                first_text[index] = display
            if (kind != "text" and index in id_columns) or (
                has_text and headers[index] not in CONTROL_HEADER and not META_HEADER.search(headers[index])
            ):
                nonempty = True
        # Keep looking after the preview window if this sheet starts with empty or numeric records.
        if number >= 76 and nonempty:
            break
    for index, example in enumerate(first_text):
        if example is not None and example not in samples[index]:
            samples[index] = samples[index][:2] + [example]
    return samples, nonempty


def _data_table(sheet):
    sheet.reset_dimensions()
    rows = iter(sheet.values)
    prefix = list(islice(rows, 16))
    number, row = _header(prefix[:12])
    if not number or dictionary_columns(row):
        return None
    row = list(row)
    while row and row[-1] is None:
        row.pop()
    labels = [normalized_header(value) for value in row]
    kind = _kind(sheet.title, labels)
    samples, nonempty = _preview(chain(prefix[number:], rows), labels, kind)
    columns = _columns(row, samples, kind)
    if not nonempty or not any(column["selectable"] for column in columns):
        return None
    return {"id": sheet.title, "header_row": number, "kind": kind, "columns": columns}


def inspect_data(path):
    """Profile workbook tabs and possible original-text fields without modifying the file."""
    with closing(workbook(path)) as book:
        return {"tables": [
            table for sheet in book.worksheets
            if sheet.sheet_state == "visible" and not IGNORED_SHEET.fullmatch(sheet.title)
            if (table := _data_table(sheet)) is not None
        ]}


def excel_identifier(value):
    """Preserve text keys verbatim apart from spacing around the value."""
    if isinstance(value, str):
        return value.strip() or None
    if type(value) is int and abs(value) < 10 ** 15:
        return str(value)
    if type(value) is float and abs(value) < 10 ** 15 and value.is_integer():
        return str(int(value))
    return None


def record_key(headers, values, kind):
    """Return safe original platform and post/comment IDs when present."""
    if kind not in {"post", "comment"}:
        return None
    available = [(normalized_header(header), value) for header, value in zip(headers, values)]
    fields = [{"平台", "platform"}, POST_ID]
    if kind == "comment":
        fields.append(COMMENT_ID)
    result = []
    for aliases in fields:
        matches = {excel_identifier(value) for key, value in available if key in aliases}
        matches.discard(None)
        if len(matches) != 1:
            return None
        result.append(matches.pop())
    return tuple(result)
