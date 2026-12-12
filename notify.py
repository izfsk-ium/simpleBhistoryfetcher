from __future__ import annotations

import re
from typing import Callable, Iterable
from urllib.parse import urlsplit, urlunsplit

import requests


TOPIC_PATTERN = re.compile(r"^[-_A-Za-z0-9]{1,64}$")


class NotifyError(RuntimeError):
    """Raised when a notification cannot be delivered."""


def split_topic_url(url: str) -> tuple[str, str]:
    """Split an ntfy topic URL into the publish root URL and topic name."""
    value = (url or "").strip().strip('"').strip("'")
    if not value:
        raise NotifyError("ntfy 地址为空，请设置 --ntfy-notify 或 NTFY_URL")
    if "://" not in value:
        value = f"https://{value}"

    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise NotifyError(
            "ntfy 地址必须是 http/https URL，例如 https://ntfy.sh/my-topic 或 ntfy.sh/my-topic"
        )

    path = parts.path.rstrip("/")
    if not path:
        raise NotifyError("ntfy 地址必须包含频道名，例如 https://ntfy.sh/my-topic")

    topic = path.rsplit("/", 1)[-1]
    if not TOPIC_PATTERN.match(topic):
        raise NotifyError(
            "ntfy 频道名只能包含字母、数字、下划线和连字符，长度不超过 64"
        )

    root_path = path.rsplit("/", 1)[0]
    root = urlunsplit((parts.scheme, parts.netloc, root_path, "", ""))
    return root, topic


def send_ntfy(
    url: str,
    message: str,
    *,
    title: str | None = None,
    tags: Iterable[str] | None = None,
    priority: int | None = None,
    token: str | None = None,
    http_post: Callable[..., requests.Response] = requests.post,
    timeout: float = 10,
) -> None:
    """Publish one JSON message to an ntfy topic."""
    root, topic = split_topic_url(url)

    payload: dict[str, object] = {"topic": topic, "message": message}
    if title:
        payload["title"] = title
    if tags:
        payload["tags"] = list(tags)
    if priority is not None:
        payload["priority"] = priority

    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        response = http_post(root, json=payload, headers=headers, timeout=timeout)
        response.raise_for_status()
    except requests.RequestException as error:
        raise NotifyError(f"发送通知失败：{error}") from error
