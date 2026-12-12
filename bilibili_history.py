from __future__ import annotations

import time
from typing import Callable

import requests


HISTORY_CURSOR_URL = "https://api.bilibili.com/x/web-interface/history/cursor"
DEFAULT_PAGE_SIZE = 30
DEFAULT_TIMEOUT = 15.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/160.0.0.0 Safari/537.36"
)


class HistoryFetchError(RuntimeError):
    """Raised when Bilibili history cannot be fetched."""


def _headers(sessdata: str) -> dict[str, str]:
    return {
        "Cookie": f"SESSDATA={sessdata}",
        "User-Agent": USER_AGENT,
        "Referer": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
    }


def _view_at(record: dict) -> int:
    try:
        return int(record.get("view_at") or 0)
    except (TypeError, ValueError):
        return 0


def fetch_recent_history(
    sessdata: str,
    since_hours: float = 48,
    *,
    now: float | None = None,
    http_get: Callable[..., requests.Response] = requests.get,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = DEFAULT_TIMEOUT,
    page_size: int = DEFAULT_PAGE_SIZE,
    logger: Callable[[str], None] | None = None,
) -> tuple[list[dict], int]:
    """Return records newer than the cutoff and the computed cutoff timestamp."""
    if since_hours <= 0:
        raise ValueError("since_hours 必须大于 0")
    if not sessdata:
        raise HistoryFetchError("缺少 SESSDATA，请先登录")

    cutoff = int((now if now is not None else time.time()) - since_hours * 3600)
    headers = _headers(sessdata)
    params: dict[str, object] = {"ps": page_size, "max": "", "view_at": "", "business": ""}
    collected: list[dict] = []
    page = 0

    while True:
        page += 1
        try:
            response = http_get(
                HISTORY_CURSOR_URL, headers=headers, params=dict(params), timeout=timeout
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as error:
            raise HistoryFetchError(f"请求 B 站历史接口失败：{error}") from error
        except ValueError as error:
            raise HistoryFetchError("B 站历史接口返回了无法解析的响应") from error

        if payload.get("code") != 0:
            raise HistoryFetchError(
                f"B 站历史接口返回错误：{payload.get('message') or payload.get('code')}"
            )

        data = payload.get("data") or {}
        records = data.get("list") or []
        if not records:
            if logger:
                logger(f"第 {page} 页：没有更多记录，停止翻页。")
            break

        reached_older = False
        kept = 0
        for record in records:
            if _view_at(record) >= cutoff:
                collected.append(record)
                kept += 1
            else:
                reached_older = True
        if logger:
            logger(f"第 {page} 页：返回 {len(records)} 条，窗口内 {kept} 条。")
        if reached_older:
            if logger:
                logger("已到达窗口起点之前，停止翻页。")
            break

        cursor = data.get("cursor") or {}
        if not cursor.get("max"):
            if logger:
                logger("B 站游标已结束，停止翻页。")
            break
        params["max"] = cursor["max"]
        params["view_at"] = cursor.get("view_at") or ""
        sleep(1)

    return collected, cutoff
