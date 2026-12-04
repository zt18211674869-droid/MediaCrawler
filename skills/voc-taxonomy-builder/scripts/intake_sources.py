"""Profile local source tables and short value samples for the intake review."""

import codecs
import csv
import json
import re
import unicodedata
from copy import deepcopy
from itertools import chain, islice
from pathlib import Path
from zipfile import BadZipFile


SUPPORTED_EXTENSIONS = frozenset({".xlsx", ".csv", ".tsv", ".jsonl", ".txt"})
KINDS = ("帖子", "评论或回复", "客服工单", "问卷或访谈", "产品测评", "用户反馈", "待判断", "其他")
COMMENT = {"评论正文", "评论或回复原文", "评论原文", "评论内容", "回复原文", "回复内容",
           "comment", "commenttext", "commentcontent", "reviewtext"}
POST = {"帖子正文或搜索摘要", "帖子标题", "帖子正文", "正文或摘要", "主帖正文", "主帖标题"}
TITLE_FIELDS = {"标题", "帖标题", "主帖标题", "帖子标题", "作品标题"}
RAW = {"原声", "用户原声", "用户反馈", "反馈", "反馈原文", "反馈内容", "原文", "原始内容",
       "问题描述", "简要描述", "评价内容", "用户评价", "意见建议", "投诉内容", "客户陈述",
       "正文", "内容", "文本", "详细内容", "详情", "标题", "问题标题", "评语", "评估", "评估意见",
       "访谈原话", "回答内容", "开放回答", "反馈描述", "feedback", "review", "text", "title", "body",
       "content", "description", "details", "assessment"}
CONTEXT = re.compile(r"客服回复|客服答复|坐席回复|处理回复|处理结果|处理意见|解决方案|跟进记录|处理记录|内部备注|参考答案")
CONTROL_FIELDS = {"评论或回复", "评论类型", "回复类型", "评论层级", "层级", "反馈类型", "数据类型", "状态"}
BACKGROUND_FIELDS = {"型号", "机型", "设备型号", "产品型号", "商品型号", "品牌", "产品名称", "商品名称", "版本号", "系统版本"}
ASSESSMENT = re.compile(r"评估|评语|评测意见|复测|测试结果|assessment|evaluation")
EXTRA = re.compile(r"作者|用户id|账号|昵称|简介|命中标签|命中关键词|判定方式|判断依据|相关性|来源|渠道|"
                   r"覆盖判定|正文来源|文件名|平台$|分类$|类别$|状态$|序号$|编号$|编码$|单号$|链接$|网址|"
                   r"时间$|日期$|部门$|联系人|邮箱|电话|手机号|粉丝|点赞|互动总数|^id$|id$|^(url|name|date|status|category)$")
SCORE_FIELD = re.compile(r"分数|评分|得分|等级|评级|百分比|比例|^score$|^rating$")
IDENTIFIER = re.compile(r"id$|编号$|编码$|单号$|序号$|链接$|网址|邮箱|电话|手机号")
QUESTION = re.compile(r"请(?:问|描述|说明|举例|填写|评价|谈谈)|哪(?:个|一|些)|您(?:认为|觉得|最|对)|为什么|如何|怎样|[?？]$")
NON_DATA_SHEET = re.compile(r"三级指标字典|修订对照|本轮修订|议题证据|试标复核|判读补充|打标与统计规则|分类总览|"
                            r"^(概览|口径说明|样本说明|主帖作者|作者(?:资料|信息|主页)?|任务记录)$")
HEADER_HINTS = RAW | COMMENT | POST | {"平台", "编号", "id", "反馈id", "帖子id", "作品id", "评论id",
                                        "工单号", "问题单号", "评测项", "题号", "受访者", "时间", "日期"}
PLACEHOLDERS = {"无数据", "暂无", "暂无数据", "无内容", "未提供", "null", "none", "nan", "n/a", "#n/a"}
ENUM = {"是", "否", "true", "false", "同意", "不同意", "通过", "未通过", "合格", "不合格", "优秀",
        "良好", "及格", "一般", "满意", "非常满意", "不满意", "中立", "差评", "好评", "待处理", "已完成",
        "进行中", "待跟进", "高", "中", "低", "优", "良", "差", "优良", "不及格", "不通过", "很满意", "较满意",
        "positive", "negative", "neutral", "high", "medium", "low", "yes", "no", "pass", "fail"}
SCORE = re.compile(r"(?:评分|得分|评估分)?\s*[:：]?\s*[+-]?\d+(?:\.\d+)?\s*"
                   r"(?:%|星|分|颗星|级|秒|分钟|毫秒|小时|天|stars?|/\s*\d+(?:\.\d+)?(?:分)?|out of \d+)?", re.I)
RECORD_CODE = re.compile(r"(?:[a-z]{0,5}[-_]?)?\d[\da-z_./:\-]*|[a-f0-9]{12,}|[A-Z]{2,}[-_][\w-]+", re.I)
MAX_SAMPLES = 3
SAMPLE_ROWS = 40


def _key(value):
    return re.sub(r"[\s_]+", "", str(value)).casefold()


def _numberlike(value):
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        return True
    return bool(SCORE.fullmatch(unicodedata.normalize("NFKC", str(value)).strip()))


def is_analysis_text(value):
    """Whether a cell contains words suitable for textual interpretation."""
    if not isinstance(value, str):
        return False
    text = unicodedata.normalize("NFKC", value.strip())
    if (not text or "\x00" in text or text.casefold() in PLACEHOLDERS or text.casefold() in ENUM
            or re.fullmatch(r"[A-F][+-]?|[一二三四五六七八九十]+[星分级]|[一二三四五]颗星", text, re.I)
            or _numberlike(text) or RECORD_CODE.fullmatch(text)):
        return False
    if re.fullmatch(r"(?:(?:https?://|www\.)\S+|\S+@\S+\.\S+)", text, re.I):
        return False
    return any(char.isalpha() for char in text)


def _header_row(prefix):
    best_score, best = -1, None
    first_content = True
    for number, row in enumerate(prefix, 1):
        cells = [cell for cell in row if cell is not None and str(cell).strip()]
        if not cells:
            continue
        first = first_content
        first_content = False
        labels = [cell.strip() for cell in cells if isinstance(cell, str) and cell.strip()]
        if not labels or len(labels) != len(cells) or max(map(len, labels)) > 250:
            continue
        keys = {_key(cell) for cell in labels}
        if {"三级编码", "三级监测指标"} <= keys or {"粉丝数", "简介"} <= keys:
            return None
        hints = len(keys & HEADER_HINTS)
        metadata = sum(bool(EXTRA.search(k) or SCORE_FIELD.search(k)) for k in keys)
        questions = sum(bool(QUESTION.search(label)) for label in labels)
        if not (first or hints or metadata or questions) and any(re.search(r"[。！？；\n]", label) for label in labels):
            continue
        # A questionnaire may use complete questions as column labels. A leading
        # structured row is stronger evidence than a short answer further down.
        score = min(len(labels), 6) + min(8, hints * 2 + metadata) + min(3, questions)
        if first and (len(labels) > 1 or questions):
            score += 3
        elif first and len(row) == 1 and len(labels[0]) <= 24:
            score += 1
        following = next((r for r in prefix[number:] if any(v is not None and str(v).strip() for v in r)), None)
        if following and len(cells) > 1 and len(following) == len(row):
            score += 1
        if len(labels) == 1 and (len(row) != 1 or "表" in labels[0] or len(labels[0]) > 16):
            score -= 2
        if score > best_score:
            best_score, best = score, (number, row)
    return best


def _kind(label, field_names, narratives):
    keys = {_key(x) for x in field_names}
    names = " ".join(keys)
    words = " ".join(narratives)
    # Explicit sheet roles and record identifiers carry more weight than the names
    # of any other data repeated in those rows.
    if COMMENT & keys or re.search(r"评论id|commentid|评论与回复", names + label):
        return "评论或回复", "字段或表名指向逐条评论、回复。"
    if re.search(r"测评|评测|测试用例|测试结果|复测", label):
        return "产品测评", "工作表或资料名称指向测评或测试记录，请对照样本确认。"
    if re.search(r"工单|投诉|售后单|客服|受理|客户陈述|报障|处理结果", names + label):
        return "客服工单", "表中有工单、客户陈述或处理环节的线索。"
    if (re.search(r"问卷|访谈|受访者|开放题|受访人|被访者|问答记录|调研", names + label)
            or any(QUESTION.search(k) for k in keys)):
        return "问卷或访谈", "表名或字段描述访谈、问卷或受访者回答。"
    if re.search(r"试验|测评|评测|测试用例|测试项|测试结果|实测|测试步骤", names + label):
        return "产品测评", "表名或字段说明这是测评或测试记录。"
    if POST & keys or re.search(r"帖子|主帖|作品id|postid", names + label):
        return "帖子", "表中有主帖、作品或帖子字段。"
    if re.search(r"用户反馈|客户反馈|用户原声|客户原声", names) and ASSESSMENT.search(names):
        return "用户反馈", "表中分列反馈与评估意见，请确认本轮关注的表达者。"
    for pattern, kind, reason in (
        (r"提交工单|工单号|来电反馈|客户反映|客服回复|客户投诉", "客服工单", "样本中有工单、客服或客户反映问题的表述。"),
        (r"受访者|访谈员|受访人|问卷第|受访编号", "问卷或访谈", "样本中有受访者或问卷作答的表述。"),
        (r"实测|测试步骤|测试用例|测试结果|测试条件|复测|实测结果", "产品测评", "样本中有测试、复测或实测结果的表述。"),
        (r"我觉得|我希望|太慢|太卡|不好用|很方便|打不开|找不到|不能用|我用|希望能", "用户反馈", "样本中有体验感受或改进诉求。"),
    ):
        if re.search(pattern, words):
            return kind, reason
    if re.search(r"用户反馈|客户反馈|评价内容|用户评价|用户原声|反馈原文", names + label):
        return "用户反馈", "表名或字段明确包含用户反馈、评价或原声。"
    return "待判断", "已找到可读文字，可按样本选择用来生成标签的内容。"


class Sample:
    def __init__(self, label):
        self.label = label
        self.values = []
        self.words = []
        self.count = self.rated = self.enums = 0

    def observe(self, value):
        if value is None or isinstance(value, (list, dict)):
            return
        text = str(value).strip()
        if not text or text.casefold() in PLACEHOLDERS:
            return
        self.count += 1
        self.rated += int(_numberlike(value))
        self.enums += int(text.casefold() in ENUM)
        short = text[:100]
        if len(text) > 100:
            short += "…"
        if short not in self.values and len(self.values) < MAX_SAMPLES:
            self.values.append(short)
        if is_analysis_text(value) and short not in self.words and len(self.words) < MAX_SAMPLES:
            self.words.append(short)


def _column(key, sample, comment_table):
    label = sample.label
    name = _key(label)
    words = sample.words
    meta = bool(EXTRA.search(name))
    paired_post = comment_table and (name in POST or name in TITLE_FIELDS or re.search(r"^(所属)?(主帖|帖子|作品)标题", name))
    selectable = bool(words)
    suggested = False
    if paired_post:
        role, selectable = "所属帖背景", False
    elif not sample.count:
        role = "样本为空"
    elif name in CONTROL_FIELDS:
        role, selectable = "分类信息", False
    elif name in BACKGROUND_FIELDS:
        role = "背景信息"
    elif not words:
        role = "数值或评分" if sample.rated else ("枚举选项" if sample.enums else "标识或结构化值")
    elif CONTEXT.search(name):
        role = "处理方或内部说明"
    elif name in COMMENT:
        role, suggested = "评论或回复原文", True
    elif meta:
        role = "辅助信息"
        selectable = not IDENTIFIER.search(name) and any(len(word) >= 8 for word in words)
    elif ASSESSMENT.search(name):
        role, suggested = "文字评估或评语", True
    elif name in POST or name in RAW:
        role, suggested = "候选分析文本", True
    elif SCORE_FIELD.search(name):
        role = "含文字的评分字段"
    elif len(words) == 1 and sample.count >= 3 and len(words[0]) <= 5:
        role = "重复短值，需确认"
    elif any(len(word) >= 5 for word in words):
        role, suggested = "样本含描述性文字", True
    else:
        role = "短文本，需确认"
    if comment_table and name not in COMMENT:
        suggested = False
    if sample.rated and words and selectable:
        role += "（含数值）"
    examples = sample.values.copy()
    if words and words[0] not in examples:
        examples = examples[:MAX_SAMPLES - 1] + [words[0]]
    return {"id": key, "label": label, "samples": examples, "selectable": selectable,
            "suggested": suggested and selectable, "role": role}


def _profile(table_id, label, header_row, names, records, context):
    fields = {key: Sample(value) for key, value in names.items()}
    with_text = False
    extra_rows = 0
    inspected = 0
    for index, record in enumerate(records, 1):
        inspected = index
        for key, value in record.items():
            if key not in fields:
                fields[key] = Sample(key)
            sample = fields[key]
            sample.observe(value)
        if not with_text:
            comments = bool({_key(s.label) for s in fields.values()} & COMMENT)
            with_text = any(_column(k, s, comments)["selectable"] for k, s in fields.items() if s.words)
        if with_text:
            extra_rows += 1
        if index >= SAMPLE_ROWS and extra_rows >= 8 and (
            index >= 256 or not any(not s.count and not EXTRA.search(_key(s.label)) for s in fields.values())
        ):
            break
    comments = bool({_key(s.label) for s in fields.values()} & COMMENT)
    columns = [_column(key, sample, comments) for key, sample in fields.items()]
    narratives = [word for col in columns if col["selectable"] for word in fields[col["id"]].words]
    kind, reason = _kind(context, [s.label for s in fields.values()], narratives)
    if kind in ("客服工单", "用户反馈", "问卷或访谈") and any(
        c["selectable"] and re.search(r"客户陈述|来电|投诉内容|问题描述|用户反馈|详细内容|用户原声|故障描述", c["label"])
        for c in columns
    ):
        for column in columns:
            if column["selectable"] and ASSESSMENT.search(_key(column["label"])):
                column.update(role="评估或复测意见，请与客户陈述区分", suggested=False)
    return {"id": table_id, "label": label, "header_row": header_row, "kind": kind,
            "reason": f"已查看 {inspected} 行。{reason}", "columns": columns}


def _table(rows, table_id, label, context):
    rows = iter(rows)
    prefix = list(islice(rows, 50))
    header = _header_row(prefix)
    if not header:
        return None
    number, row = header
    names = {str(i): str(value).strip() if value is not None and str(value).strip() else f"第{i}列"
             for i, value in enumerate(row, 1)}
    records = ({str(i): value for i, value in enumerate(row, 1)}
               for row in chain(prefix[number:], rows))
    return _profile(table_id, label, number, names, records, context)


def _xlsx(path):
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    tables = []
    try:
        for sheet in book.worksheets:
            if NON_DATA_SHEET.search(sheet.title):
                continue
            table = _table(sheet.values, sheet.title, sheet.title, sheet.title)
            if table:
                tables.append(table)
    finally:
        book.close()
    if len(tables) == 1 and tables[0]["kind"] == "待判断":
        kind, _ = _kind(path.stem, (), ())
        if kind != "待判断":
            tables[0]["kind"] = kind
            tables[0]["reason"] += f" 文件名提示可能属于{kind}。"
    return tables


def text_encoding(path):
    """Choose the same text encoding for the sample and subsequent full extraction."""
    with Path(path).open("rb") as stream:
        prefix = stream.read(4)
        if prefix.startswith((codecs.BOM_UTF32_BE, codecs.BOM_UTF32_LE)):
            options = ("utf-32",)
        elif prefix.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
            options = ("utf-16",)
        elif prefix.startswith(codecs.BOM_UTF8):
            options = ("utf-8-sig",)
        else:
            options = ("utf-8-sig", "gb18030")
        for encoding in options:
            stream.seek(0)
            decoder = codecs.getincrementaldecoder(encoding)()
            try:
                for block in iter(lambda: stream.read(128 * 1024), b""):
                    decoder.decode(block)
                decoder.decode(b"", final=True)
                return encoding
            except UnicodeDecodeError:
                if encoding == options[-1]:
                    raise


def _plain(lines, context):
    records = ({"text": line} for line in lines)
    return _profile("text", "逐行文本", 0, {"text": "原文"}, records, context)


def _result(name, tables, error=""):
    usable = [t for t in tables if any(c["selectable"] for c in t["columns"])]
    detail = error or ("可预览样本：" + "、".join(t["label"] for t in usable)
                       if usable else "未检出可供分析的文字。请核对是否只有评分、编号、元数据或空行。")
    return {"name": name, "usable": bool(usable), "detail": detail, "tables": tables}


GOAL_FOCUS = re.compile(r"(?:分析|聚焦|研究|关注|提取|选取|只用|只看|仅看|重点看|主要看|使用)")
GOAL_NEGATIVE = re.compile(r"不要|不想|不用|无需|不看|不分析|不关注|不考虑|不纳入|忽略|排除|而非|不是")
QUOTED = re.compile(r"[「『“\"《【]([^」』”\"》】]+)[」』”\"》】]")
SPEAKER = {
    "评测": re.compile(r"复测|工程师评估|内部评估|质检|测评|评测|测试(?:观点|结论|意见|结果)"),
    "客户": re.compile(r"(?:客户|用户|消费者)(?:陈述|描述|诉求|投诉|反馈|原声|原话|评价)|客诉"),
    "处理方": re.compile(r"客服(?:的)?(?:回复|答复)|坐席(?:回复|答复)|处理结果|处理意见"),
}
GOAL_KINDS = {"帖子": "帖子", "主帖": "帖子", "评论": "评论或回复", "工单": "客服工单",
              "问卷": "问卷或访谈", "访谈": "问卷或访谈"}


def _focused_target(requirements, labels):
    positive, negative = set(), set()
    # Retain exclusions as exclusions even when the two directives share a sentence.
    for clause in re.split(r"[；;。\n，,]|(?=不要|忽略|排除|而非|但不)", requirements):
        if not clause.strip():
            continue
        if re.search(r"不(?:光|仅|只是|只|限于)|除.+(?:以外|之外)", clause):
            return None
        denied = GOAL_NEGATIVE.search(clause)
        focus = GOAL_FOCUS.search(clause)
        if not denied and not focus:
            continue
        fragment = clause[denied.end():] if denied else clause[focus.end():]
        literals = QUOTED.findall(fragment)
        roles = {("speaker", role) for role, pattern in SPEAKER.items() if pattern.search(fragment)}
        plain = re.sub(r"(?:这一列|这列|栏位|字段|列)\s*$", "", fragment.strip())
        if literals:
            mode = "sheet" if re.search(r"[」』”\"》】]\s*(?:工作表|表格|表页|页|表)\s*$", fragment) else "literal"
            found = {(mode, name.strip()) for name in literals}
        elif plain in labels:
            found = {("literal", plain)}
        elif roles:
            found = roles
        else:
            # Generic kinds are accepted only when they are the actual requested object,
            # e.g. “只看评论”, not inside a requirement such as “研究评论数量的变化”.
            found = {("kind", kind) for label, kind in GOAL_KINDS.items()
                     if re.fullmatch(r"(?:本次|这些|用户|帖子下的)?"+label+r"(?:表|数据|原文|内容)?[。！! ]*", fragment.strip())}
        (negative if denied else positive).update(found)
    if len(positive) != 1 or positive & negative:
        return None
    target = positive.pop()
    if target[0] == "literal" and any(("speaker", role) in negative and pattern.search(target[1])
                                      for role, pattern in SPEAKER.items()):
        return None
    if target[0] == "speaker" and any(mode == "literal" and SPEAKER[target[1]].search(label)
                                      for mode, label in negative):
        return None
    return target, negative


def _goal_columns(table, target):
    mode, name = target
    cols = [col for col in table["columns"] if col["selectable"]]
    if mode == "sheet":
        return [col for col in cols if col["suggested"]] if table["label"] == name else []
    if mode == "literal":
        return [col for col in cols if col["label"].strip() == name]
    if mode == "kind":
        return [col for col in cols if col["suggested"]] if table["kind"] == name else []
    if name == "处理方":
        return [col for col in cols if CONTEXT.search(col["label"])]
    if name == "评测":
        matches = [col for col in cols if (ASSESSMENT.search(_key(col["label"]))
                   or re.search(r"质检|检测结论|测试结论", col["label"]))
                   and not re.search(r"(?:客户|用户|消费者)(?:评价|评估|评语)", col["label"])]
        if matches:
            return matches
        if table["kind"] == "产品测评":
            return [col for col in cols if col["suggested"]]
        return [col for col in cols if any(re.search(r"^(?:工程师)?(?:实测|复测|质检)(?:后|发现|结果|显示|确认|为)",
                                                    sample) for sample in col["samples"])]
    matches = [col for col in cols if SPEAKER["客户"].search(col["label"])]
    if matches:
        return matches
    if table["kind"] in ("客服工单", "用户反馈"):
        return [col for col in cols if col["suggested"] and not ASSESSMENT.search(_key(col["label"]))]
    return []


def suggest_for_goal(tables, requirements):
    """Return an independent proposal. Field IDs still refer to the sampled source."""
    proposed = deepcopy(tables)
    for table in proposed:
        table["suggested_table"] = any(col["selectable"] for col in table["columns"])
    labels = {col["label"].strip() for table in proposed for col in table["columns"]}
    focus = _focused_target(requirements or "", labels)
    if focus is None:
        return proposed
    target, exclusions = focus
    for table in proposed:
        excluded = {col["id"] for unwanted in exclusions for col in _goal_columns(table, unwanted)}
        matched = [col for col in _goal_columns(table, target) if col["id"] not in excluded]
        mode, name = target
        # Duplicate physical columns can share a label; do not silently combine
        # both unless the user can distinguish the intended source.
        ambiguous = mode == "literal" and len(matched) > 1
        selected = {col["id"] for col in matched} if not ambiguous else set()
        for col in table["columns"]:
            col["suggested"] = col["id"] in selected
        table["suggested_table"] = bool(matched)
        if ambiguous:
            table["reason"] += f" 同名的「{name}」列均有文字，请按样本点选。"
        elif not selected:
            table["reason"] += " 本表未识别出符合当前指定目标的文字列，可人工改选。"
        else:
            labels = "、".join(col["label"] for col in matched)
            if target == ("speaker", "评测") or (mode == "literal" and SPEAKER["评测"].search(name)):
                table["kind"] = "产品测评"
            table["reason"] += f" 按本轮研究要求建议分析「{labels}」。"
    return proposed


def inspect_text(text):
    return _result("粘贴原声", [_plain(text.splitlines(), "")])


def inspect_source(path):
    path = Path(path)
    suffix = path.suffix.lower()
    try:
        if not path.is_file():
            return _result(path.name, [], "找不到文件，或选择的是目录。")
        if suffix == ".xlsx":
            tables = _xlsx(path)
        elif suffix in {".csv", ".tsv", ".jsonl", ".txt"}:
            with path.open(encoding=text_encoding(path), newline="") as stream:
                if suffix == ".jsonl":
                    records = (json.loads(line) for line in stream if line.strip())
                    table = _profile("data", "JSONL 记录", 0, {}, (r for r in records if isinstance(r, dict)), path.stem)
                elif suffix == ".txt":
                    table = _plain(stream, path.stem)
                else:
                    table = _table(csv.reader(stream, delimiter="," if suffix == ".csv" else "\t"),
                                   "data", "数据表", path.stem)
                tables = [table] if table else []
        else:
            return _result(path.name, [], "可使用 XLSX、CSV、TSV、JSONL、TXT 或粘贴原声。")
        return _result(path.name, tables)
    except ImportError:
        return _result(path.name, [], "读取 Excel 需要 openpyxl。也可使用 CSV 或粘贴原声。")
    except PermissionError:
        return _result(path.name, [], "文件无法打开。请确认读取权限，或选择可读取的副本。")
    except (BadZipFile, OSError, EOFError, KeyError, ValueError, SyntaxError, csv.Error, RuntimeError):
        return _result(path.name, [], "文件格式无法读取。请核对内容或将原声另存为 UTF-8 CSV。")
