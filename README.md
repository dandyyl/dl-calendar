# Notion 日历 → Apple 日历

GitHub Actions 从 Notion 数据库读取事件并发布 iCalendar（`.ics`）文件。iPhone 可订阅该文件，之后由 Apple 日历定期刷新。这是从 Notion 到日历的单向订阅。

## 配置通用日历

1. Fork 仓库或将工作流和脚本复制到自己的仓库。在 Notion 创建有读取权限的内部集成，然后打开目标数据库，从右上角菜单的「连接」添加该集成。
2. 在 GitHub 仓库 **Settings → Secrets and variables → Actions** 添加下列 Secrets 和 Variables。
3. 打开 **Actions → Sync Notion Calendar → Run workflow**。勾选 `dry_run` 可先读取 Notion 并校验文件。取消勾选后运行可在默认分支发布。默认每天在 UTC 16:00 排程一次，实际启动时间由 GitHub 调度。
4. 打开仓库生成的 `calendar.ics` 文件并复制 **Raw** 的 HTTPS 地址。在 iPhone 选择「日历 → 添加日历 → 添加订阅日历」，输入地址。选择 iCloud 账户可在同一 Apple 账户的其他设备上看到订阅。参见 [Apple 订阅日历说明](https://support.apple.com/102301)。

| 类型 | 配置 | 用途 |
| --- | --- | --- |
| Secret | `NOTION_TOKEN` | Notion 内部集成密钥 |
| Secret | `NOTION_DATABASE_ID` | Notion 数据库 ID。只有一个数据源时可自动选择 |
| Secret | `NOTION_DATA_SOURCE_ID` | 可直接指定数据源。数据库有多个数据源时必填 |
| Variable | `CALENDAR_MODE` | 通用日历设置为 `generic`。省略时使用健身模式 |
| Variable | `CALENDAR_DATE_PROPERTY` | 日期属性的名称。有且只有一个日期属性时可省略 |
| Variable | `CALENDAR_TITLE_PROPERTY` | 标题属性的名称。通常可自动识别 |
| Variable | `CALENDAR_NAME` | 订阅日历名称，默认「Notion 日历」 |
| Variable | `CALENDAR_TIMEZONE` | 没有偏移量或时区的时间使用此 IANA 时区，默认 `UTC` |
| Variable | `CALENDAR_OUTPUT` | 仓库根目录下的 ICS 文件名，通用模式默认 `calendar.ics` |

通用模式读取所选数据源的日期属性，支持全天、跨天和带时间的事件。它同步整个数据源中的有效日期条目，Notion 视图中的筛选条件不会应用。日期清空或记录归档后，事件会在下一次成功同步中移除。发布到公开仓库后，文件和 Git 历史中的事件标题、日期和时间均可公开读取。请使数据源只包含你愿意公开的条目。

现有健身日历沿用 `NOTION_DATABASE_ID`、`TRAIN_TIME`、双提醒和 `fitness.ics` 地址。升级后已订阅的设备会按原地址刷新。

## 本地运行

使用 Python 3.9 或更新版本。脚本从环境变量或被 Git 忽略的 `.env` 读取配置。需要额外 IANA 时区而本机缺少时区库时，可安装 `tzdata`。

```sh
python scripts/generate_ics.py --mode generic --mock
python -m unittest discover -s tests -v
```

第一条用样例数据生成 `calendar.mock.ics`。配置 Notion 连接后，移除 `--mock` 即可生成真实订阅文件。另可用 `--out` 或 `OUTFILE` 指定本地路径。
