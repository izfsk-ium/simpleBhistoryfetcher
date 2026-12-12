from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Callable, TextIO
from urllib.parse import unquote

import qrcode
import requests


QRCODE_GENERATE_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
QRCODE_POLL_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"
NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
SESSION_FILENAME = "SESSION"
COOKIE_FIELDS = ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

STATUS_WAITING = 86101
STATUS_SCANNED = 86090
STATUS_EXPIRED = 86038
STATUS_SUCCESS = 0


class LoginError(RuntimeError):
    """Raised when Bilibili login cannot be completed."""


@dataclass
class QRCodeInfo:
    key: str
    url: str


def _headers() -> dict[str, str]:
    return {"User-Agent": USER_AGENT}


def _default_session_path() -> Path:
    return Path(__file__).resolve().parent / SESSION_FILENAME


def request_qrcode(
    http_get: Callable[..., requests.Response] = requests.get, timeout: float = 15
) -> QRCodeInfo:
    try:
        response = http_get(QRCODE_GENERATE_URL, headers=_headers(), timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as error:
        raise LoginError(f"请求二维码失败：{error}") from error
    except ValueError as error:
        raise LoginError("二维码接口返回了无法解析的响应") from error

    if payload.get("code") != 0:
        raise LoginError(f"B 站拒绝生成二维码：{payload.get('message') or payload.get('code')}")

    data = payload.get("data") or {}
    key = data.get("qrcode_key")
    url = data.get("url")
    if not key or not url:
        raise LoginError("二维码接口缺少 qrcode_key 或登录地址")
    return QRCodeInfo(key=str(key), url=str(url))


def render_qr_text(content: str, border: int = 1) -> str:
    qr = qrcode.QRCode(border=border)
    qr.add_data(content)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    lines: list[str] = []
    for index in range(0, len(matrix), 2):
        top = matrix[index]
        bottom = matrix[index + 1] if index + 1 < len(matrix) else [False] * len(top)
        lines.append(
            "".join(
                "█" if upper and lower else "▀" if upper else "▄" if lower else " "
                for upper, lower in zip(top, bottom)
            )
        )
    return "\n".join(lines)


def print_qrcode(content: str, stream: TextIO | None = None) -> None:
    stream = stream or sys.stdout
    try:
        stream.write(render_qr_text(content) + "\n")
    except UnicodeEncodeError:
        qr = qrcode.QRCode(border=2)
        qr.add_data(content)
        qr.make(fit=True)
        qr.print_ascii(out=stream, invert=True)


def _store_cookie_header(cookies: dict[str, str], header: str) -> None:
    pair = header.split(";", 1)[0]
    name, separator, value = pair.partition("=")
    if separator and name.strip():
        cookies[name.strip()] = value.strip()


def extract_cookies(response: requests.Response, data: dict) -> dict[str, str]:
    cookies: dict[str, str] = {}

    for cookie in getattr(response, "cookies", []) or []:
        if getattr(cookie, "name", None):
            cookies[str(cookie.name)] = str(cookie.value)

    raw_headers = getattr(getattr(response, "raw", None), "headers", None)
    getlist = getattr(raw_headers, "getlist", None)
    if callable(getlist):
        for header in getlist("Set-Cookie") or []:
            _store_cookie_header(cookies, header)

    cookie_info = data.get("cookie_info") or {}
    for cookie in cookie_info.get("cookies") or []:
        name = cookie.get("name")
        if name and cookie.get("value") is not None:
            cookies[str(name)] = str(cookie["value"])

    redirect_url = data.get("url")
    if redirect_url and "?" in str(redirect_url):
        query = str(redirect_url).split("?", 1)[1]
        for parameter in query.split("&"):
            name, separator, value = parameter.partition("=")
            if separator and name in COOKIE_FIELDS and name not in cookies:
                cookies[name] = unquote(value)

    return cookies


def poll_qrcode(
    key: str,
    http_get: Callable[..., requests.Response] = requests.get,
    timeout: float = 15,
) -> tuple[int, str, dict[str, str]]:
    try:
        response = http_get(
            QRCODE_POLL_URL,
            params={"qrcode_key": key},
            headers=_headers(),
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as error:
        raise LoginError(f"轮询扫码状态失败：{error}") from error
    except ValueError as error:
        raise LoginError("扫码状态接口返回了无法解析的响应") from error

    if payload.get("code") != 0:
        raise LoginError(f"B 站拒绝查询扫码状态：{payload.get('message') or payload.get('code')}")

    data = payload.get("data") or {}
    status = int(data.get("code", STATUS_WAITING))
    message = str(data.get("message") or "")
    cookies = extract_cookies(response, data) if status == STATUS_SUCCESS else {}
    return status, message, cookies


def login_with_qrcode(
    *,
    http_get: Callable[..., requests.Response] = requests.get,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    announce: Callable[[str], None] = print,
    print_scan_code: Callable[[str], None] = print_qrcode,
    interval: float = 2.0,
    max_wait: float = 180.0,
) -> dict[str, str]:
    info = request_qrcode(http_get=http_get)
    announce("请使用 B 站手机客户端扫描终端中的二维码。")
    print_scan_code(info.url)

    deadline = clock() + max_wait
    announced_scanned = False
    while clock() < deadline:
        status, message, cookies = poll_qrcode(info.key, http_get=http_get)
        if status == STATUS_SUCCESS:
            if not cookies.get("SESSDATA"):
                raise LoginError("登录成功但未取得 SESSDATA，请重试")
            announce("扫码登录成功。")
            return cookies
        if status == STATUS_EXPIRED:
            raise LoginError("二维码已失效，请重新运行以获取新二维码")
        if status == STATUS_SCANNED and not announced_scanned:
            announce("已扫码，请在手机上确认登录。")
            announced_scanned = True
        elif message:
            announce(message)
        sleep(interval)

    raise LoginError(f"等待扫码超时（{int(max_wait)} 秒），请重新运行")


def check_login(
    cookies: dict[str, str],
    http_get: Callable[..., requests.Response] = requests.get,
    timeout: float = 15,
) -> tuple[bool, str]:
    sessdata = (cookies.get("SESSDATA") or "").strip()
    if not sessdata:
        return False, ""

    try:
        response = http_get(
            NAV_URL,
            headers={**_headers(), "Cookie": f"SESSDATA={sessdata}"},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as error:
        raise LoginError(f"检查登录状态失败：{error}") from error
    except ValueError as error:
        raise LoginError("登录状态接口返回了无法解析的响应") from error

    data = payload.get("data") or {}
    is_login = payload.get("code") == 0 and bool(data.get("isLogin"))
    return is_login, str(data.get("uname") or "")


def session_path() -> Path:
    return _default_session_path()


def load_session(path: Path | None = None) -> dict[str, str] | None:
    path = path or _default_session_path()
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not payload.get("SESSDATA"):
        return None
    return {field: str(payload[field]) for field in COOKIE_FIELDS if payload.get(field)}


def save_session(cookies: dict[str, str], path: Path | None = None) -> Path:
    path = path or _default_session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        field: cookies[field] for field in COOKIE_FIELDS if cookies.get(field)
    }
    payload["saved_at"] = int(time.time())

    descriptor, temporary_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".session-", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    return path


def ensure_session(
    path: Path | None = None,
    *,
    allow_interactive: bool = True,
    force_login: bool = False,
    http_get: Callable[..., requests.Response] = requests.get,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    announce: Callable[[str], None] = print,
    print_scan_code: Callable[[str], None] = print_qrcode,
) -> dict[str, str]:
    path = path or _default_session_path()
    cookies = None if force_login else load_session(path)
    if cookies:
        is_valid, username = check_login(cookies, http_get=http_get)
        if is_valid:
            announce(f"已复用本地 SESSION：{username or 'B 站用户'}")
            return cookies
        announce("本地 SESSION 已失效，需要重新扫码登录。")

    if not allow_interactive:
        raise LoginError(
            "本地 SESSION 缺失或已失效；请先手动运行 --login-only 完成扫码登录"
        )

    cookies = login_with_qrcode(
        http_get=http_get,
        sleep=sleep,
        clock=clock,
        announce=announce,
        print_scan_code=print_scan_code,
    )
    saved_path = save_session(cookies, path)
    announce(f"登录状态已保存到 {saved_path.name}（请勿分享该文件）。")
    return cookies
