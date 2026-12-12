from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import sys

import requests

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from HistorySyncTool.bilibili_history import HistoryFetchError, fetch_recent_history
from HistorySyncTool.bilibili_login import LoginError, ensure_session, session_path
from HistorySyncTool.notify import NotifyError, send_ntfy
from HistorySyncTool.process import DBManager, GlobalVariable, HistoryEntry


DEFAULT_SINCE_HOURS = 48.0
TRUTHY = {"1", "true", "yes", "on"}


def _env_verbose() -> bool:
    return os.environ.get("VERBOSE", "").strip().lower() in TRUTHY


def _env_ntfy_url() -> str | None:
    return os.environ.get("NTFY_URL") or None


@dataclass
class RunSummary:
    since_hours: float
    cutoff: int
    fetched: int
    convertible: int
    inserted: int
    duplicates: int
    skipped: int
    db_path: Path

    def notification_message(self) -> str:
        start = datetime.fromtimestamp(self.cutoff).strftime("%Y-%m-%d %H:%M:%S")
        return (
            f"窗口：最近 {self.since_hours:g} 小时（起点 {start}）\n"
            f"抓取 {self.fetched} 条，新增 {self.inserted} 条，"
            f"已存在 {self.duplicates} 条，跳过 {self.skipped} 条\n"
            f"数据库：{self.db_path}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="history-sync",
        description="扫码登录或复用本地 SESSION，抓取最近 48 小时的 B 站观看历史并增量写入 SQLite。",
    )
    parser.add_argument(
        "--since-hours",
        type=float,
        default=DEFAULT_SINCE_HOURS,
        metavar="HOURS",
        help=f"抓取窗口小时数（默认 {DEFAULT_SINCE_HOURS:g}）",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(__file__).resolve().parent / GlobalVariable.DB_Name,
        metavar="PATH",
        help=f"目标 SQLite 文件（默认 {GlobalVariable.DB_Name}）",
    )
    parser.add_argument(
        "--session",
        type=Path,
        default=session_path(),
        metavar="PATH",
        help="SESSION 文件路径（默认工具目录下的 SESSION）",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=_env_verbose(),
        help="输出逐页抓取、逐条写入/跳过等详细日志（也可用 VERBOSE=1 环境变量启用）",
    )
    parser.add_argument(
        "--ntfy-notify",
        "--ntfy",
        "--ntfy--notify",
        dest="ntfy_url",
        metavar="URL",
        default=_env_ntfy_url(),
        help="完成后向 ntfy 频道发送成功/失败消息，例如 https://ntfy.sh/my-topic（也可用 NTFY_URL）",
    )
    parser.add_argument(
        "--ntfy-token",
        default=os.environ.get("NTFY_TOKEN", ""),
        metavar="TOKEN",
        help="受保护 ntfy 频道的访问令牌（也可用 NTFY_TOKEN 环境变量）",
    )
    login_group = parser.add_mutually_exclusive_group()
    login_group.add_argument(
        "--login-only",
        action="store_true",
        help="仅执行扫码登录并保存 SESSION，然后退出（用于首次登录或续期）",
    )
    login_group.add_argument(
        "--no-login",
        action="store_true",
        help="不进入扫码流程；SESSION 缺失或失效时直接失败（适合 systemd 定时任务）",
    )
    return parser


def run(args: argparse.Namespace) -> RunSummary:
    if args.since_hours <= 0:
        raise ValueError("--since-hours 必须大于 0")

    cookies = ensure_session(args.session, allow_interactive=not args.no_login)
    sessdata = cookies.get("SESSDATA", "")
    log = print if args.verbose else None

    print(f"正在抓取最近 {args.since_hours:g} 小时的 B 站历史……")
    records, cutoff = fetch_recent_history(sessdata, args.since_hours, logger=log)
    print(f"时间窗口起点：{datetime.fromtimestamp(cutoff):%Y-%m-%d %H:%M:%S}")

    entries: list[HistoryEntry] = []
    skipped = 0
    for record in records:
        try:
            entries.append(HistoryEntry.from_api_record(record))
        except ValueError:
            skipped += 1
            if log:
                log(f"跳过不支持的业务类型：{record.get('title') or '无标题'}")

    inserted = 0
    if entries:
        with DBManager(args.db) as manager:
            inserted = manager.insert_records(entries, logger=log)

    duplicates = len(entries) - inserted
    print(
        f"完成：抓取 {len(records)} 条，可写入 {len(entries)} 条，"
        f"新增 {inserted} 条，已存在 {duplicates} 条，跳过 {skipped} 条。"
    )
    print(f"数据库：{args.db}")

    return RunSummary(
        since_hours=args.since_hours,
        cutoff=cutoff,
        fetched=len(records),
        convertible=len(entries),
        inserted=inserted,
        duplicates=duplicates,
        skipped=skipped,
        db_path=Path(args.db),
    )


def _notify(args: argparse.Namespace, title: str, message: str, tags: list[str], priority: int) -> None:
    if not args.ntfy_url:
        return
    try:
        send_ntfy(
            args.ntfy_url,
            message,
            title=title,
            tags=tags,
            priority=priority,
            token=args.ntfy_token or None,
        )
    except NotifyError as error:
        print(f"通知发送失败：{error}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.since_hours <= 0:
        print("错误：--since-hours 必须大于 0。", file=sys.stderr)
        return 2

    if args.login_only:
        try:
            ensure_session(args.session, force_login=True)
        except (LoginError, OSError) as error:
            _notify(args, "HistoryHub 登录失败", f"扫码登录失败：{error}", ["warning"], 4)
            print(f"登录失败：{error}", file=sys.stderr)
            return 1
        _notify(args, "HistoryHub 登录完成", "SESSION 已保存，可运行定时同步。", ["key"], 3)
        return 0

    try:
        summary = run(args)
    except LoginError as error:
        _notify(args, "HistoryHub 同步失败", f"登录失败：{error}", ["warning"], 4)
        print(f"登录失败：{error}", file=sys.stderr)
        return 1
    except HistoryFetchError as error:
        _notify(args, "HistoryHub 同步失败", f"获取历史失败：{error}", ["warning"], 4)
        print(f"获取历史失败：{error}", file=sys.stderr)
        return 1
    except requests.RequestException as error:
        _notify(args, "HistoryHub 同步失败", f"网络请求失败：{error}", ["warning"], 4)
        print(f"网络请求失败：{error}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        _notify(args, "HistoryHub 同步失败", f"同步失败：{error}", ["warning"], 4)
        print(f"文件或数据库操作失败：{error}", file=sys.stderr)
        return 1

    _notify(
        args,
        "HistoryHub 同步完成",
        summary.notification_message(),
        ["white_check_mark"],
        3,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
