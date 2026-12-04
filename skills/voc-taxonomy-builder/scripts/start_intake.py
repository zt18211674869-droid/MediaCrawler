"""打开本机标签构建表单，保存本轮确认的资料与要求。"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, urlsplit

from intake_receipt import DIALOG_SUBMISSION, sampling_size
from intake_sources import SUPPORTED_EXTENSIONS, inspect_source, inspect_text, suggest_for_goal


FORM = Path(__file__).resolve().parents[1] / "assets" / "intake.html"
MODES = ("data", "brief")
AXES = ("auto", "function", "experience", "custom")


class ClosedIntake(ValueError):
    pass


def candidates(files, directories):
    for path in files:
        yield path, True
    for directory in directories:
        directory = directory.expanduser()
        try:
            entries = sorted(directory.iterdir(), key=lambda entry: entry.name.casefold())
        except OSError:
            # Show an unavailable location alongside the other candidates and keep the brief-only route usable.
            if directory.is_file():
                raise ValueError("--source-dir 需要指定目录。")
            yield directory, False
            continue
        for entry in entries:
            if entry.name.startswith((".", "~$")) or entry.suffix.lower() not in SUPPORTED_EXTENSIONS:
                continue
            plain = entry.suffix.lower() == ".txt"
            if plain and entry.stem.casefold() in {"readme", "license", "changelog", "requirement", "requirements"}:
                continue
            try:
                info = entry.lstat()
            except OSError:
                continue
            if (stat.S_ISREG(info.st_mode)
                    and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN):
                yield entry, not plain


def event(status, **values):
    line = json.dumps({"status": status, **values}, ensure_ascii=False) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()


def text_field(data, key):
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{key} 需要填写文本。")
    return value


def unique_ids(value, message):
    if (not isinstance(value, list) or not all(isinstance(item, str) for item in value)
            or len(value) != len(set(value))):
        raise ValueError(message)
    return value


def source_kind(table):
    kind = table.get("kind")
    return kind if kind and kind != "待判断" else "其他文本"


def file_fingerprint(path):
    try:
        info = path.stat()
    except OSError:
        return None
    if stat.S_ISREG(info.st_mode):
        return {"size": info.st_size, "mtime_ns": info.st_mtime_ns}
    return None


def selected_tables(source, choices):
    if not isinstance(choices, list) or not choices:
        raise ValueError(f"请在 {source['name']} 里至少选择一张表和一个分析字段。")
    available = {table["id"]: table for table in source["tables"]}
    selected = []
    for choice in choices:
        if not isinstance(choice, dict):
            raise ValueError("工作表选择有误，请重新勾选。")
        table_id = text_field(choice, "table_id")
        # Removing a used table also prevents duplicate or ambiguous mappings.
        table = available.pop(table_id, None)
        if table is None:
            raise ValueError(f"{source['name']} 中选择的工作表无效或重复。")
        ids = unique_ids(choice.get("column_ids"), "请选择用来生成标签的文字，每列只选一次。")
        references = unique_ids(choice.get("reference_ids", []), "补充背景有误，请重新勾选。")
        columns = {col["id"]: col for col in table["columns"]}
        if not ids or any(not columns.get(col_id, {}).get("selectable") for col_id in ids):
            raise ValueError(f"请在「{table['label']}」中选择至少一列可分析的文字。")
        if any(not columns.get(col_id, {}).get("samples") for col_id in references):
            raise ValueError(f"「{table['label']}」中的补充背景有误，请重新勾选。")
        if set(ids) & set(references):
            raise ValueError(f"「{table['label']}」中的同一列只能用于分析或参考。")
        selected.append({
            "table_id": table_id, "label": table["label"], "header_row": table["header_row"],
            "kind": source_kind(table),
            "columns": [{"id": idx, "label": columns[idx]["label"]} for idx in ids],
            "references": [{"id": idx, "label": columns[idx]["label"]} for idx in references],
        })
    return selected


def read_prefill(path):
    if not path:
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("预填文件需要是 JSON 对象。")
    values = {key: text_field(data, key) for key in
              ("mode", "axis", "requirements", "pasted_text") if key in data}
    if "sample_size" in data:
        values["sample_size"] = sampling_size(data)
    if values.get("mode") and values["mode"] not in MODES:
        raise ValueError("预填的构建方式无效。")
    if values.get("axis") and values["axis"] not in AXES:
        raise ValueError("预填的一级划分方式无效。")
    return values


def safe_filename(name):
    if (not name or name in {".", ".."} or PureWindowsPath(name).is_reserved()
            or name.endswith((".", " ")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)):
        raise ValueError("所选文件名无效，请重新选择本机文件。")
    return name


def publish_new_json(path, result):
    # Temporary file and destination share a filesystem. Publishing must never replace an earlier run.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                     dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        if os.name == "nt":
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class Intake:
    def __init__(self, output, prefill, candidates, uploads):
        self.output = output
        self.prefill = prefill
        self.uploads = uploads
        self.sources = {}
        self.paths = {}
        self.fingerprints = {}
        self.presentation_id = None
        self.upload_keys = {}
        self.keep = set()
        self.lock = threading.Lock()
        self.status = "waiting"
        seen = set()
        for path, selected in candidates:
            path = path.expanduser().resolve()
            if path not in seen:
                seen.add(path)
                self.add(path, selected)

    def add(self, path, selected=True):
        key = secrets.token_hex(10)
        fingerprint = file_fingerprint(path)
        info = inspect_source(path)
        if info["usable"] and (fingerprint is None or file_fingerprint(path) != fingerprint):
            info = {**info, "usable": False, "tables": [], "detail": "读取时文件已发生变化，请重新添加。"}
        detail = info["detail"]
        if info["usable"] and not selected:
            detail += " 请确认这是本轮原声后勾选。"
        source = {"id": key, "name": info["name"], "usable": info["usable"],
                  "detail": detail, "selected": selected, "tables": info.get("tables", [])}
        self.paths[key] = path
        self.fingerprints[key] = fingerprint
        self.sources[key] = source
        return source

    def check_source(self, key):
        source = self.sources.get(key)
        if not source or not source["usable"]:
            raise ValueError("选中的数据源不可用，请检查当前选项。")
        if file_fingerprint(self.paths[key]) != self.fingerprints[key]:
            raise ValueError(f"{source['name']} 在预览后发生变化，请取消勾选旧文件，重新添加后确认。")
        return source

    def check_open(self):
        if self.status != "waiting":
            raise ClosedIntake("这次表单已经结束。")

    def present(self):
        with self.lock:
            self.check_open()
            first = self.presentation_id is None
            self.presentation_id = secrets.token_urlsafe(24)
            return self.presentation_id, first

    def check_presentation(self, data):
        if not self.presentation_id or text_field(data, "presentation_id") != self.presentation_id:
            raise ValueError("请刷新并打开本轮弹窗，再从弹窗中确认提交。")

    def state(self):
        with self.lock:
            self.check_open()
            requirements = self.prefill.get("requirements", "")
            return {"sources": [self.source_view(src, requirements) for src in self.sources.values()],
                    "prefill": self.prefill}

    @staticmethod
    def source_view(source, requirements):
        return {**source, "tables": suggest_for_goal(source["tables"], requirements)}

    def suggest(self, data):
        requirements = text_field(data, "requirements")
        keys = unique_ids(data.get("source_ids", []), "请重新选择需要建议的数据源。")
        with self.lock:
            self.check_open()
            if any(key not in self.sources for key in keys):
                raise ValueError("请求的文件不在当前表单中。")
            return [self.source_view(self.sources[key], requirements) for key in keys]

    def upload(self, name, stream, length):
        name = safe_filename(name)
        directory = Path(tempfile.mkdtemp(dir=self.uploads))
        path = directory / name
        digest = hashlib.sha256()
        registered = False
        try:
            with path.open("xb") as out:
                while length:
                    chunk = stream.read(min(length, 1024 * 1024))
                    if not chunk:
                        raise ValueError("文件传输中断，请重新添加。")
                    out.write(chunk)
                    digest.update(chunk)
                    length -= len(chunk)
            upload_key = (name.casefold(), digest.digest())
            with self.lock:
                self.check_open()
                if upload_key in self.upload_keys:
                    return self.sources[self.upload_keys[upload_key]]
                source = self.add(path)
                self.upload_keys[upload_key] = source["id"]
                registered = source["usable"]
                return source
        finally:
            if not registered:
                shutil.rmtree(directory)

    def data_selection(self, data, requirements):
        keys = unique_ids(data.get("source_ids", []), "选中的文件有误，请重新勾选。")
        mappings = data.get("mappings", {})
        if not isinstance(mappings, dict) or set(mappings) != set(keys):
            raise ValueError("请在每份已勾选的文件中选择用来生成标签的文字。")
        selected = []
        for key in keys:
            source = self.source_view(self.check_source(key), requirements)
            tables = selected_tables(source, mappings[key])
            detail = "、".join(f"{table['label']}（{table['kind']}）" for table in tables)
            selected.append({"path": str(self.paths[key]), "name": source["name"], "detail": detail,
                             "fingerprint": self.fingerprints[key], "tables": tables})
        pasted = text_field(data, "pasted_text")
        pasted_kind = ""
        if pasted.strip():
            info = inspect_text(pasted)
            if not info["usable"]:
                raise ValueError(info["detail"])
            pasted_kind = source_kind(next(iter(info["tables"]), {}))
        else:
            pasted = ""
        if not selected and not pasted:
            raise ValueError("请选择包含文本的数据源或粘贴要分析的内容。")
        return selected, pasted, pasted_kind

    def submit(self, data):
        mode, axis = text_field(data, "mode"), text_field(data, "axis")
        if mode not in MODES or axis not in AXES:
            raise ValueError("请选择构建方式和一级标签划分方式。")
        requirements = text_field(data, "requirements").strip()
        if (mode == "brief" or axis == "custom") and not requirements:
            raise ValueError("请填写研究对象、目标或自定义划分要求。")
        selected = []
        pasted = ""
        pasted_kind = ""
        with self.lock:
            self.check_open()
            self.check_presentation(data)
            if mode == "data":
                selected, pasted, pasted_kind = self.data_selection(data, requirements)
            result = {"mode": mode, "axis": axis, "requirements": requirements,
                      "mapping_version": 1, "pasted_text": pasted, "pasted_kind": pasted_kind,
                      "sources": selected, "submitted_via": DIALOG_SUBMISSION}
            if mode == "data":
                result["sample_size"] = sampling_size(data)
            publish_new_json(self.output, result)
            self.keep = {Path(item["path"]).parent for item in selected}
            self.status = "confirmed"

    def finish(self, status):
        with self.lock:
            if self.status == "waiting":
                self.status = status

    def cancel(self):
        with self.lock:
            self.check_open()
            self.status = "cancelled"

    def cleanup(self):
        for child in self.uploads.iterdir():
            if child not in self.keep:
                shutil.rmtree(child)
        if not any(self.uploads.iterdir()):
            self.uploads.rmdir()


def handler_for(intake, prefix, html):
    class Handler(BaseHTTPRequestHandler):
        # Browsers may preconnect without issuing a request.
        timeout = 3

        def log_message(self, *args):
            pass

        def send_body(self, status, kind, body):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def reply(self, status, **payload):
            self.send_body(status, "application/json; charset=utf-8",
                           json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        def route(self):
            path = urlsplit(self.path).path
            host = f"127.0.0.1:{self.server.server_port}"
            origin = self.headers.get("Origin")
            if (not path.startswith(prefix) or self.headers.get("Host") != host
                    or origin not in (None, f"http://{host}")):
                return None
            return path[len(prefix):]

        def dialog_request(self):
            origin = f"http://127.0.0.1:{self.server.server_port}"
            return (self.headers.get("Origin") == origin
                    and self.headers.get("Sec-Fetch-Site") == "same-origin"
                    and self.headers.get("Sec-Fetch-Mode") in ("cors", "same-origin")
                    and self.headers.get_content_type() == "application/json")

        def do_GET(self):
            route = self.route()
            if route == "":
                self.send_body(200, "text/html; charset=utf-8", html)
            elif route == "state":
                try:
                    self.reply(200, **intake.state())
                except ValueError as error:
                    self.reply(409, error=str(error))
            else:
                self.reply(404, error="表单地址无效。")

        def do_POST(self):
            route = self.route()
            if route not in {"file", "suggest", "present", "submit", "cancel"}:
                self.reply(404, error="表单地址无效。")
                return
            if route in {"present", "submit"} and not self.dialog_request():
                self.reply(403, error="请在本机浏览器的构建弹窗内确认提交。")
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
                if length < 0:
                    raise ValueError("未收到完整请求。")
                self.connection.settimeout(30)
                if route == "file":
                    name = parse_qs(urlsplit(self.path).query).get("name", [""])[0]
                    source = intake.upload(name, self.rfile, length)
                    self.reply(200, source=intake.source_view(source, intake.prefill.get("requirements", "")))
                    return
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("请提交本轮表单内容。")
                if route == "suggest":
                    self.reply(200, sources=intake.suggest(data))
                    return
                if route == "present":
                    presentation_id, first = intake.present()
                    self.reply(200, ok=True, presentation_id=presentation_id)
                    if first:
                        event("presented")
                    return
                if route == "submit":
                    intake.submit(data)
                else:
                    intake.cancel()
                self.reply(200, ok=True)
            except ClosedIntake as error:
                self.reply(409, error=str(error))
            except ValueError as error:
                self.reply(400, error=str(error))
            except FileExistsError:
                self.reply(409, error="本轮参数文件已存在，请取消并使用新的输出路径。")
            except (BrokenPipeError, ConnectionResetError):
                return
            except OSError:
                self.reply(500, error="未能读写本轮文件，请检查资料位置或可用磁盘空间。")
    return Handler


def open_browser(url):
    try:
        opened = webbrowser.open(url)
    except (OSError, webbrowser.Error):
        opened = False
    if not opened:
        event("browser_unavailable", url=url)


def run(args):
    output = args.output.expanduser().resolve()
    if output.exists():
        raise ValueError("本轮参数文件已存在，请使用新的输出路径。")
    prefill = read_prefill(args.prefill)
    html = FORM.read_bytes()
    output.parent.mkdir(parents=True, exist_ok=True)
    uploads = Path(tempfile.mkdtemp(prefix="intake-sources-", dir=output.parent))
    try:
        intake = Intake(output, prefill, candidates(args.source, args.source_dir), uploads)
    except BaseException:
        uploads.rmdir()
        raise
    prefix = "/" + secrets.token_urlsafe(24) + "/"
    try:
        with ThreadingHTTPServer(("127.0.0.1", 0), handler_for(intake, prefix, html)) as server:
            server.daemon_threads = False  # Wait for the confirmation response and open uploads before cleanup.
            server.timeout = 0.15
            url = f"http://127.0.0.1:{server.server_port}{prefix}"
            event("waiting", url=url)
            if not args.no_browser:
                threading.Thread(target=open_browser, args=(url,), daemon=True).start()
            deadline = time.monotonic() + args.timeout
            while intake.status == "waiting" and time.monotonic() < deadline:
                server.handle_request()
            intake.finish("timeout")
    finally:
        intake.cleanup()
    event(intake.status, **({"output": str(output)} if intake.status == "confirmed" else {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, action="append", default=[], help="本轮候选数据文件，可重复")
    parser.add_argument("--source-dir", type=Path, action="append", default=[],
                        help="在指定目录的第一层寻找数据文件，可重复")
    parser.add_argument("--prefill", type=Path, help="从对话预填的 UTF-8 JSON 文件")
    parser.add_argument("--output", required=True, type=Path, help="确认后写入的新 JSON 文件路径")
    parser.add_argument("--timeout", type=int, default=900, help="等待用户提交的秒数")
    parser.add_argument("--no-browser", action="store_true", help="打印真实表单地址，手动打开")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout 须为正数。")
    try:
        run(args)
    except (OSError, ValueError) as error:
        print(f"启动或保存表单时出错：{error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        event("cancelled")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
