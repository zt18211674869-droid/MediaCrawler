"""打开逐条打标弹窗，只保存用户确认的标签字典、数据和文字列。"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, urlsplit
from zipfile import BadZipFile

from workbooks import inspect_data, load_taxonomy


FORM = Path(__file__).resolve().parents[1] / "assets" / "intake.html"
ROLES = ("taxonomy", "data")


def event(status, **payload):
    line = json.dumps({"status": status, **payload}, ensure_ascii=False) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()


def fingerprint(path):
    info = path.stat()
    return {"size": info.st_size, "mtime_ns": info.st_mtime_ns}


def save_new(path, payload):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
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


def table_mapping(tables, choices):
    if not isinstance(choices, list) or not choices:
        raise ValueError("每个选中的 Excel 至少需要一张工作表和一列原文。")
    remaining = {table["id"]: table for table in tables}
    result = []
    for choice in choices:
        if not isinstance(choice, dict) or not isinstance(choice.get("sheet"), str):
            raise ValueError("工作表选择无效，请刷新后重新选择。")
        table = remaining.pop(choice["sheet"], None)
        column_ids = choice.get("column_ids")
        if (table is None or not isinstance(column_ids, list) or not column_ids
                or any(type(column) is not int for column in column_ids)
                or len(column_ids) != len(set(column_ids))):
            raise ValueError("请选择要打标的工作表和文字列。")
        available = {column["id"]: column["label"] for column in table["columns"] if column["selectable"]}
        if any(column not in available for column in column_ids):
            raise ValueError(f"「{table['id']}」有列不可作为打标原文，请重新选择。")
        result.append({"sheet": table["id"], "header_row": table["header_row"], "kind": table["kind"],
                       "columns": [{"id": column, "label": available[column]} for column in sorted(column_ids)]})
    return result


class Intake:
    def __init__(self, output, uploads, taxonomy_paths, source_paths):
        self.output = output
        self.uploads = uploads
        self.entries = {}
        self.paths = {}
        self.stamps = {}
        self.upload_keys = {}
        self.keep = set()
        self.lock = threading.Lock()
        self.presentation = None
        self.status = "waiting"
        for role, paths in (("taxonomy", taxonomy_paths), ("data", source_paths)):
            for path in dict.fromkeys(item.expanduser().resolve() for item in paths):
                self.add(role, path)

    def add(self, role, path):
        key = secrets.token_hex(12)
        entry = {"id": key, "name": path.name, "role": role, "usable": False}
        stamp = None
        try:
            if path.suffix.lower() != ".xlsx" or not path.is_file():
                raise ValueError("请选择可读取的 .xlsx 文件。")
            stamp = fingerprint(path)
            if role == "taxonomy":
                data = load_taxonomy(path)
                entry.update(title=data["title"], leaf_count=data["leaf_count"], usable=True)
            else:
                tables = inspect_data(path)["tables"]
                usable = any(column["selectable"] for table in tables for column in table["columns"])
                entry.update(tables=tables, usable=usable)
                if not usable:
                    entry["error"] = "没有找到可用于打标的文字列。"
            if stamp != fingerprint(path):
                raise ValueError("文件在读取期间发生了变化，请重新添加。")
        except (OSError, BadZipFile, ValueError) as error:
            entry = {"id": key, "name": path.name, "role": role, "usable": False,
                     "error": str(error) if isinstance(error, ValueError) else "无法读取 Excel，请检查文件。"}
        self.entries[key] = entry
        self.paths[key] = path
        self.stamps[key] = stamp
        return entry

    def ensure_waiting(self):
        if self.status != "waiting":
            raise ValueError("本轮弹窗已经结束。")

    def present(self):
        with self.lock:
            self.ensure_waiting()
            first = self.presentation is None
            self.presentation = secrets.token_urlsafe(24)
            return self.presentation, first

    def state(self):
        with self.lock:
            self.ensure_waiting()
            return {"entries": list(self.entries.values())}

    def upload(self, role, name, stream, length):
        if (role not in ROLES or Path(name).suffix.lower() != ".xlsx" or PureWindowsPath(name).is_reserved()
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)):
            raise ValueError("请选择文件名有效的 .xlsx 文件。")
        directory = Path(tempfile.mkdtemp(dir=self.uploads))
        path = directory / name
        digest = hashlib.sha256()
        saved = False
        try:
            with path.open("xb") as target:
                while length:
                    block = stream.read(min(length, 1024 * 1024))
                    if not block:
                        raise ValueError("文件读取未完成，请重新添加。")
                    target.write(block)
                    digest.update(block)
                    length -= len(block)
            key = (role, name.casefold(), digest.digest())
            with self.lock:
                self.ensure_waiting()
                if key in self.upload_keys:
                    return self.entries[self.upload_keys[key]]
                entry = self.add(role, path)
                self.upload_keys[key] = entry["id"]
                saved = entry["usable"]
                return entry
        finally:
            if not saved:
                shutil.rmtree(directory)

    def artifact(self, key, role):
        if not isinstance(key, str):
            raise ValueError("请选择本轮弹窗内可用的文件。")
        item = self.entries.get(key)
        if not item or item["role"] != role or not item["usable"]:
            raise ValueError("请选择本轮弹窗内可用的文件。")
        path = self.paths[key]
        try:
            unchanged = self.stamps[key] == fingerprint(path)
        except OSError:
            unchanged = False
        if not unchanged:
            raise ValueError(f"「{item['name']}」已变化，请重新添加后确认。")
        return item, {"path": str(path), "name": item["name"], "fingerprint": self.stamps[key]}

    def submit(self, data):
        with self.lock:
            self.ensure_waiting()
            if not self.presentation or data.get("presentation_id") != self.presentation:
                raise ValueError("请在本轮弹窗内重新确认并开始打标。")
            _, taxonomy = self.artifact(data.get("taxonomy_id"), "taxonomy")
            selections = data.get("sources")
            if not isinstance(selections, list) or not selections:
                raise ValueError("请选择至少一份待打标数据。")
            sources = []
            used = {taxonomy["path"]}
            for selection in selections:
                if not isinstance(selection, dict):
                    raise ValueError("数据文件的选择无效。")
                item, source = self.artifact(selection.get("id"), "data")
                if source["path"] in used:
                    raise ValueError("请将每份 Excel 只选择一次。")
                used.add(source["path"])
                source["tables"] = table_mapping(item["tables"], selection.get("tables"))
                sources.append(source)
            save_new(self.output, {"submitted_via": "tagging_dialog", "taxonomy": taxonomy, "sources": sources})
            self.keep = {Path(path).parent for path in used}
            self.status = "confirmed"

    def stop(self, status):
        with self.lock:
            if self.status == "waiting":
                self.status = status

    def cancel(self):
        with self.lock:
            self.ensure_waiting()
            self.status = "cancelled"

    def cleanup(self):
        for folder in self.uploads.iterdir():
            if folder not in self.keep:
                shutil.rmtree(folder)
        if not any(self.uploads.iterdir()):
            self.uploads.rmdir()


def handler_for(intake, prefix, html):
    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def send_body(self, status, media_type, content):
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(content)

        def reply(self, status, payload):
            self.send_body(status, "application/json; charset=utf-8",
                           json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        def route(self):
            parsed = urlsplit(self.path)
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host or not parsed.path.startswith(prefix):
                return None
            return parsed.path[len(prefix):]

        def do_GET(self):
            route = self.route()
            if route == "":
                self.send_body(200, "text/html; charset=utf-8", html)
            elif route == "state":
                try:
                    self.reply(200, intake.state())
                except ValueError as error:
                    self.reply(409, {"error": str(error)})
            else:
                self.reply(404, {"error": "弹窗地址无效。"})

        def do_POST(self):
            route = self.route()
            if route not in {"file", "present", "submit", "cancel"}:
                self.reply(404, {"error": "弹窗地址无效。"})
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            media_type = "application/octet-stream" if route == "file" else "application/json"
            if (self.headers.get("Origin") != origin or self.headers.get("Sec-Fetch-Site") != "same-origin"
                    or self.headers.get("Sec-Fetch-Mode") not in ("cors", "same-origin")
                    or self.headers.get_content_type() != media_type):
                self.reply(403, {"error": "请在本机浏览器的打标弹窗内操作。"})
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
                if length < 1:
                    raise ValueError("未收到完整内容。")
                self.connection.settimeout(30)
                if route == "file":
                    params = parse_qs(urlsplit(self.path).query)
                    role = params.get("role", [""])[0]
                    name = params.get("name", [""])[0]
                    self.reply(200, {"entry": intake.upload(role, name, self.rfile, length)})
                    return
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("请提交有效的弹窗配置。")
                if route == "present":
                    token, first = intake.present()
                    self.reply(200, {"presentation_id": token})
                    if first:
                        event("presented")
                    return
                if route == "submit":
                    intake.submit(data)
                else:
                    intake.cancel()
                self.reply(200, {"ok": True})
            except ValueError as error:
                self.reply(400, {"error": str(error)})
            except FileExistsError:
                self.reply(409, {"error": "配置文件已存在，请为本轮使用新的路径。"})
            except (BrokenPipeError, ConnectionResetError):
                return
            except OSError:
                self.reply(500, {"error": "本机文件读写失败，请检查权限或存储空间。"})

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
        raise ValueError("配置文件已存在，请为本轮使用新的路径。")
    output.parent.mkdir(parents=True, exist_ok=True)
    html = FORM.read_bytes()
    uploads = Path(tempfile.mkdtemp(prefix="tagging-inputs-", dir=output.parent))
    try:
        intake = Intake(output, uploads, args.taxonomy, args.source)
    except BaseException:
        uploads.rmdir()
        raise
    prefix = "/" + secrets.token_urlsafe(24) + "/"
    try:
        with ThreadingHTTPServer(("127.0.0.1", 0), handler_for(intake, prefix, html)) as server:
            server.daemon_threads = False
            server.timeout = .15
            url = f"http://127.0.0.1:{server.server_port}{prefix}"
            event("waiting", url=url)
            if not args.no_browser:
                threading.Thread(target=open_browser, args=(url,), daemon=True).start()
            deadline = time.monotonic() + args.timeout
            while intake.status == "waiting" and time.monotonic() < deadline:
                server.handle_request()
            intake.stop("timeout")
    finally:
        intake.cleanup()
    event(intake.status, **({"output": str(output)} if intake.status == "confirmed" else {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--taxonomy", type=Path, action="append", default=[], help="可供选用的字典 Excel")
    parser.add_argument("--source", type=Path, action="append", default=[], help="可供选用的待打标 Excel")
    parser.add_argument("--output", type=Path, required=True, help="本轮确认后保存的 JSON 文件")
    parser.add_argument("--timeout", type=int, default=900, help="等待用户提交的秒数")
    parser.add_argument("--no-browser", action="store_true", help="由宿主打开返回的本机页面")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout 须为正数。")
    try:
        run(args)
    except (OSError, ValueError) as error:
        print(f"无法启动逐条打标弹窗：{error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        event("cancelled")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
