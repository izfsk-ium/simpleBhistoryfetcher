主要流程

    通过终端二维码完成哔哩哔哩扫码登录。
    保存并复用本地 SESSION 文件，支持登录有效性检查和强制续期。
    抓取最近指定小时数（默认 48 小时）的观看记录。
    支持视频、番剧、直播、文章等业务类型；不支持的记录会被跳过。
    下载并压缩封面为 JPEG，存入 SQLite 的 BLOB 字段。
    基于内容哈希去重，兼容旧记录并自动迁移数据库结构。
    可通过 ntfy 发送同步成功或失败通知。

核心文件

    history_sync_cli.py：命令行入口及参数处理。
    bilibili_login.py：二维码登录、Cookie 保存和登录校验。
    bilibili_history.py：分页抓取和时间窗口过滤。
    process.py：数据转换、封面处理、SQLite 建表和增量写入。
    notify.py：ntfy 通知。
    requirements.txt：依赖 requests、Pillow 和 qrcode。

运行特性

    默认数据库：db.bilibili.sqlite3
    支持 --since-hours、--db、--session、--verbose
    支持 --login-only 单独登录和 --no-login 无交互模式
    支持环境变量 VERBOSE、NTFY_URL、NTFY_TOKEN
