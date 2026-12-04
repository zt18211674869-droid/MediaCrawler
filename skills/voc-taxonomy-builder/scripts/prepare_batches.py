"""Prepare bounded discovery and validation batches from the confirmed data."""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
import unicodedata
from contextlib import closing
from itertools import groupby
from pathlib import Path

from intake_receipt import sampling_size
from read_confirmed import records


BATCH_BYTES = 8000
BATCH_RECORDS = 80
OVERLAP = 80
REFERENCE_BYTES = 1000
GROUP_HEADERS = {
    "帖子id", "主帖id", "原帖id", "笔记id", "作品id", "postid", "threadid",
    "工单id", "工单号", "工单编号", "ticketid", "会话id", "conversationid",
}
PLATFORM_HEADERS = {"平台", "来源平台", "platform"}


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")


def digest(value):
    return hashlib.sha256(packed(value)).hexdigest()


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def group_for(row, content_key):
    refs = {re.sub(r"[\s_-]+", "", normalized(col["label"])): col["value"] for col in row["references"]
            if isinstance(col["value"], (str, int)) and not isinstance(col["value"], bool)}
    for key in sorted(GROUP_HEADERS & refs.keys()):
        group = normalized(str(refs[key]))
        if group:
            platform = next((refs[p] for p in sorted(PLATFORM_HEADERS & refs.keys())), "")
            kind = "ticket" if key.startswith(("工单", "ticket")) else (
                "conversation" if key in {"会话id", "conversationid"} else "post"
            )
            return kind, normalized(str(platform)), group
    return "text", content_key


def index_rows(db, intake, seed):
    db.executescript("""
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            stratum TEXT NOT NULL,
            draw TEXT NOT NULL,
            group_key TEXT NOT NULL,
            unique_text INTEGER NOT NULL,
            payload BLOB NOT NULL
        );
        CREATE TABLE seen (key TEXT PRIMARY KEY) WITHOUT ROWID;
    """)
    count = unique = 0
    with db:
        for count, row in enumerate(records(intake), start=1):
            stratum = packed([row["source"], row["table"], row["kind"]]).decode("utf-8")
            content_key = digest([normalized(field["text"]) for field in row["fields"]])
            first = db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (digest([stratum, content_key]),)).rowcount
            group_key = digest([seed, group_for(row, content_key)])
            draw = digest([seed, row["source"], row["table"], row["row"]])
            db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?)",
                       (count, stratum, draw, group_key, first, packed(row)))
            unique += first
        db.execute("DROP TABLE seen")
    if not count:
        raise ValueError("选定资料中没有可用于生成标签的文字。")
    return count, unique


def quotas(strata, count, seed):
    # Give each available stratum one slot before allocating the rest by capacity.
    balanced = sorted(strata, key=lambda item: digest([seed, item[0]]))[:count]
    allocation = {scope: 1 for scope, _ in balanced}
    remaining = count - len(allocation)
    capacity = sum(size - 1 for _, size in balanced)
    if remaining:
        remainders = []
        for scope, size in balanced:
            share, remainder = divmod(remaining * (size - 1), capacity)
            allocation[scope] += share
            remainders.append((remainder, scope))
        unassigned = count - sum(allocation.values())
        # Stable sorting preserves the seeded tie-breaking order.
        for _, scope in sorted(remainders, key=lambda item: item[0], reverse=True)[:unassigned]:
            allocation[scope] += 1
    return allocation


def select_rows(db, size, total, unique, seed):
    db.execute("CREATE TABLE chosen (id INTEGER PRIMARY KEY)")
    if size == "all":
        db.execute("INSERT INTO chosen SELECT id FROM items")
        strata = db.execute("SELECT COUNT(DISTINCT stratum) FROM items").fetchone()[0]
        return total, strata, strata
    strata = list(db.execute("SELECT stratum, COUNT(*) FROM items WHERE unique_text GROUP BY stratum"))
    included = min(size, unique)
    allocation = quotas(strata, included, seed)
    db.execute("CREATE INDEX draw_pool ON items(stratum, draw) WHERE unique_text")
    for scope, limit in allocation.items():
        db.execute("""
            INSERT INTO chosen SELECT id FROM items
            WHERE unique_text AND stratum = ? ORDER BY draw LIMIT ?
        """, (scope, limit))
    return included, len(strata), len(allocation)


def choose_holdout(db, count):
    db.execute("CREATE TABLE holdout (group_key TEXT PRIMARY KEY) WITHOUT ROWID")
    if count < 20:
        return 0
    target = round(count / 5)
    discovery_by_scope = dict(db.execute("""
        SELECT stratum, COUNT(*) FROM items JOIN chosen USING (id) GROUP BY stratum
    """))
    groups = db.execute("""
        SELECT group_key, stratum, COUNT(*) FROM items JOIN chosen USING (id)
        GROUP BY group_key, stratum ORDER BY group_key, stratum
    """)
    held = 0
    independent_groups = 0
    for key, entries in groupby(groups, key=lambda row: row[0]):
        independent_groups += 1
        scope_counts = [(scope, size) for _, scope, size in entries]
        size = sum(size for _, size in scope_counts)
        if held + size <= target and all(discovery_by_scope[scope] > n for scope, n in scope_counts):
            held += size
            db.execute("INSERT INTO holdout VALUES (?)", (key,))
            for scope, n in scope_counts:
                discovery_by_scope[scope] -= n
        if held == target and independent_groups >= 5:
            break
    if independent_groups < 5:
        db.execute("DELETE FROM holdout")
        return 0
    return held


def shrink_background(references):
    kept = []
    excerpted = False
    remaining = REFERENCE_BYTES
    for column in references:
        size = len(packed(column)) + 1
        if size <= remaining:
            kept.append(column)
            remaining -= size
            continue
        excerpted = True
        value = column["value"]
        if isinstance(value, str) and remaining > 100:
            clipped = {**column, "value": value.encode("utf-8")[:remaining].decode("utf-8", errors="ignore")}
            while clipped["value"] and len(packed(clipped)) + 1 > remaining:
                clipped["value"] = clipped["value"][:int(len(clipped["value"]) * 0.75)]
            if clipped["value"]:
                kept.append(clipped)
                remaining -= len(packed(clipped)) + 1
    return kept, excerpted


def text_parts(base, field):
    template = {**field, "label": field["label"][:120], "text": ""}
    text = field["text"]
    start = 0
    while start < len(text):
        lower, upper = start + 1, min(len(text), start + BATCH_BYTES)
        end = start
        while lower <= upper:
            middle = (lower + upper) // 2
            candidate = {**base, "fields": [{**template, "text": text[start:middle]}]}
            if len(packed(candidate)) < BATCH_BYTES:
                end = middle
                lower = middle + 1
            else:
                upper = middle - 1
        if end == start:
            raise ValueError("单条材料的字段信息超过分批预算，无法保留原文定位。")
        if end < len(text):
            floor = start + (end - start) * 3 // 5
            boundary = max(text.rfind(mark, floor, end) for mark in "\n。！？；.!?;")
            if boundary >= floor:
                end = boundary + 1
        yield {**template, "text": text[start:end], "offset": start}
        if end == len(text):
            break
        start = end - min(OVERLAP, (end - start) // 5)


def fragments(identifier, row):
    row = {**row, "record_id": f"R{identifier:09d}", "part": 1, "parts": 1}
    line = packed(row) + b"\n"
    if len(line) <= BATCH_BYTES:
        yield line
        return
    references, excerpted = shrink_background(row["references"])
    base = {**row, "references": references, "part": 9999999999, "parts": 9999999999}
    if excerpted:
        base["background_excerpted"] = True
    # Reserve room for the character offset written on each fragment.
    values = [value for field in row["fields"] for value in text_parts(base, {**field, "offset": 9999999999})]
    for number, value in enumerate(values, start=1):
        line = packed({**base, "fields": [value], "part": number, "parts": len(values)}) + b"\n"
        if len(line) > BATCH_BYTES:
            raise ValueError("分段后仍超过分批预算。")
        yield line


def write_stage(db, output, stage):
    heldout = "IN" if stage == "validation" else "NOT IN"
    rows = db.execute(f"""
        SELECT id, payload FROM items JOIN chosen USING (id)
        WHERE group_key {heldout} (SELECT group_key FROM holdout)
        ORDER BY draw
    """)
    batches = []
    stream = None
    try:
        for identifier, payload in rows:
            for line in fragments(identifier, json.loads(payload)):
                if (not stream or batch["records"] >= BATCH_RECORDS
                        or batch["estimated_tokens"] + len(line) > BATCH_BYTES):
                    if stream:
                        stream.close()
                    name = f"{stage}-{len(batches) + 1:04d}.jsonl"
                    stream = (output / name).open("wb")
                    batch = {"name": name, "stage": stage, "estimated_tokens": 0, "records": 0}
                    batches.append(batch)
                stream.write(line)
                batch["estimated_tokens"] += len(line)
                batch["records"] += 1
    finally:
        if stream:
            stream.close()
    return batches


def prepare(intake_path, output):
    intake_bytes = intake_path.read_bytes()
    intake = json.loads(intake_bytes.decode("utf-8-sig"))
    checksum = hashlib.sha256(intake_bytes).hexdigest()
    seed = checksum[:16]
    size = sampling_size(intake)
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"输出目录已存在，请选择新位置：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        scratch = Path(work)
        staging = scratch / "batches"
        staging.mkdir()
        with closing(sqlite3.connect(scratch / "records.sqlite3")) as db:
            total, unique = index_rows(db, intake, seed)
            included, strata, sampled_strata = select_rows(db, size, total, unique, seed)
            validation = choose_holdout(db, included)
            batches = write_stage(db, staging, "discovery") + write_stage(db, staging, "validation")
        manifest = {
            "version": 1, "intake_sha256": checksum, "seed": seed, "sample_size": size,
            "sampling_method": "all_rows" if size == "all" else "stratified_random_after_deduplication",
            "source_records": total, "unique_records": unique, "included_records": included,
            "strata": strata, "sampled_strata": sampled_strata,
            "discovery_records": included - validation, "validation_records": validation,
            "estimated_tokens_method": "serialized_utf8_bytes", "batch_token_limit": BATCH_BYTES,
            "batch_record_limit": BATCH_RECORDS, "batch_count": len(batches), "batches": batches,
        }
        (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
        if output.exists():
            raise FileExistsError(f"输出目录已存在，请选择新位置：{output}")
        staging.rename(output)
    return {key: value for key, value in manifest.items() if key != "batches"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intake", required=True, type=Path, help="表单已提交的本轮构建配置")
    parser.add_argument("--output", required=True, type=Path, help="用于保存分批材料的新目录")
    args = parser.parse_args()
    try:
        summary = prepare(args.intake, args.output)
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as exc:
        print(f"分批准备失败：{exc}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(args.output.resolve()), **summary}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
