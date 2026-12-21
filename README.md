# Zectrix API Usage Dashboard

这个目录按职责分成三层：

```text
api_usage.py    获取并规范化 GPT (VMISS CPA) / DeepSeek / AGY 用量
usage_image.py  生成 400x300 1-bit 黑白 PNG
push_usage.py   通过 Zectrix Open API 推送图片
```

## 安装

```bash
cd /data/CODE/ZECTRIX
python3 -m pip install -r requirements.txt
```

GPT 从 VMISS CPA 获取配额。凭据可设为 `CPA_MGMT_KEY`，也可以保存在
以下文件中（权限 `600`），便于 systemd 或 cron 读取：

```text
~/.config/zectrix/cpa_mgmt_key
```

生成和推送脚本都支持 `--provider gpt`；可通过 `--cpa-mgmt-key-file` 或
`CPA_MGMT_KEY_FILE` 指定其他凭据文件。DeepSeek Dashboard Token 继续使用：

```text
~/.config/zectrix/deepseek_dashboard_token
```

## 生成预览图

```bash
python3 usage_image.py
```

默认生成当前目录的 `./api_usage.png`，后续每次运行直接覆盖该文件。输出为
设备原生 400x300 1-bit PNG，不经过 JPEG 或其他有损压缩，也不再上传
800x600 图片交给服务端二次缩放。可以使用 `--output` 指定其他位置。

`preview/` 目录存放两类文件：

- `preview_v1.png` / `preview_v2.png` / `preview_v3.png`：三张设计的提交样本，
  供快速查看效果，不参与自动轮换；
- `tmp_v1.png` / `tmp_v2.png` / `tmp_v3.png`：实际推送时按设计生成的临时图片，
  已被 `.gitignore` 排除，不会提交。

Banner 左侧使用按东八区日期轮换的 AI Coding Slogan。同一天重复生成时
保持不变，英文和中文严格隔天交替；右侧显示东八区更新时间。
项目内置精简的 Noto Sans SC Medium 字体子集（`assets/fonts/NotoSansSC-Slogan-Medium.otf`），
在 400x300 的 E-Ink 面板上比 Bold 字重更轻、更清晰。
设置 `SLOGAN_FONT_FILE` 可以使用本机其他中文字体；本地存在 `assets/fonts/msyh.ttc`
或 `msyhbd.ttc` 时会作为后备字体使用。

图片设计支持注册多个实现。默认的 `rotate` 会按东八区自然日自动选择设计：
Slogan 仍然保持原有的 14 条轮换和英文/中文隔天交替。当前自动轮换名单固定
为 V1 和 V2，因此继续严格隔日切换；V3 已注册为手动选择设计，不改变现有
轮换行为。当前内置设计为：

- `daily-grid`：V1，横向用量网格版，参与自动轮换
- `ring-gauge`：V2，环形配额仪表盘，参与自动轮换
- `big`：V3，上半屏显示 GPT PRO 周配额和重置倒计时；下半屏显示
  CPA 本周期的 token 总量和缓存命中率、本周期和历史累计的美元估算，以及各 Key 对应的两项金额。超过 4
  个 Key 时每 15 分钟切换一组。此设计不参与自动轮换。

第一页（`daily-grid`、`ring-gauge`）读取 GPT Plus 的 5 小时和周额度，第二页
（`big`）读取 GPT PRO 周额度。两页分别向 CPA 的 `/usage/quota` 请求
`?plan=plus` 和 `?plan=pro`，只显示与套餐匹配的实时额度。
可通过 `CPA_PLUS_QUOTA_ACCOUNT` 或 `~/.config/zectrix/cpa_plus_quota_account`
核对第一页的上游账号邮箱，第二页对应 `CPA_BIG_QUOTA_ACCOUNT` 或
`~/.config/zectrix/cpa_big_quota_account`。如果返回其他账号，额度显示为不可用。
第二页下半屏通过 CPA 的 `/usage/dashboard` 读取统计。首次从 PRO 的周重置时间
向前推 7 天确定起点，之后将同一账号的已确认窗口保存在用量库旁的 `.cycle-state` 文件中。
到期后收到同一账号的新窗口，或到期前重置时间至少后移 60 秒且额度已用比例下降时，切换至新起点。
小于 60 秒的重置时间漂移、短暂取不到配额或返回其他账号，均不移动起点。
期间 CPA 全站消耗计入 `CYCLE`，收集器保存的所有历史消耗计入 `TOTAL`，不随周期重置。
右侧 `USAGE` 的金额显示一位小数，细线下是按用户 API Key 列出的明细。
左侧 `CYCLE TOKENS` 是本周期内所有 Key 的总 token 数；`CACHE HIT` 是同一周期内
命中缓存的输入 token 总数除以输入 token 总数，显示一位小数。没有输入时，命中率显示 `N/A`。
尚无有效周期时，本周期读数显示 `N/A`，`TOTAL` 仍可用。

如果确认发生了 OpenAI `GLOBAL RESET`，但 PRO 的周重置时间没有变化，可以在 CPA 服务器
手动记录实际重置时间。用准确的时间（带时区）替换示例中的 `RESET_TIME`：

```bash
python3 /opt/cliproxyapi/cpa_dashboard.py \
  --cycle-state /var/lib/cli-proxy-api/usage_stats.db.cycle-state \
  --confirm-global-reset RESET_TIME  # 格式：YYYY-MM-DDTHH:MM:SS+08:00
```

时间必须处在已确认的有效周期内，且不能早于当前 `CYCLE ORIGIN` 或晚于现在。
下次刷新起，第二页的本周期金额、token 和缓存命中率从这个时间算起；上方的 `RESET`
和 `TOTAL` 都不受影响。下一个确认的周起点晚于这次重置时，自动恢复按周统计。

更新 CPA 收集器时，将本仓库的 `cpa_dashboard.py` 放在 `usage_collector.py` 同目录，
并应用 `deploy/cpa-usage-collector-dashboard.patch`。该补丁基于已支持 `?plan=plus`
和 `?plan=pro` 的收集器版本，为已鉴权的 `/usage/dashboard` 添加统计接口。

可以在 `~/.config/zectrix/cpa_key_labels.json` 中为 `big` 页配置 Key 别名。
JSON 的键使用 CPA 返回的 `api_key_masked`，值是显示名称，例如
`{"sk-example...AB12": "workspace"}`。也可通过 `CPA_KEY_LABELS_FILE` 指定配置路径。

```bash
# 查看可用设计
python3 usage_image.py --list-designs

# 固定使用当前设计
python3 usage_image.py --design daily-grid

# 固定使用第二版环形仪表盘
python3 usage_image.py --design ring-gauge

# 固定使用第三版大数字仪表盘
python3 usage_image.py --design big

# 或通过环境变量固定设计
USAGE_IMAGE_DESIGN=daily-grid python3 usage_image.py
```

单个 Provider 暂时不可用时，图片仍会生成，失败区域显示
`UNAVAILABLE`。两个 Provider 都不可用时命令退出，不生成新图片。

## 测试

测试集中放在 `test/` 目录，运行完整测试套件：

```bash
python3 -m unittest discover -s test -t .
```

## 配置 Zectrix

安全保存 Open API Key：

```bash
install -d -m 700 ~/.config/zectrix
read -rsp 'Zectrix API Key: ' ZECTRIX_KEY
printf '\n'
printf '%s' "$ZECTRIX_KEY" > ~/.config/zectrix/api_key
chmod 600 ~/.config/zectrix/api_key
unset ZECTRIX_KEY
```

如果 API Key 下只有一台设备，程序会自动发现。存在多台设备时，将目标设备
ID 保存到：

```bash
read -rp 'Zectrix Device ID: ' ZECTRIX_DEVICE
printf '%s' "$ZECTRIX_DEVICE" > ~/.config/zectrix/device_id
chmod 600 ~/.config/zectrix/device_id
unset ZECTRIX_DEVICE
```

也可以使用环境变量：

```text
ZECTRIX_API_KEY
ZECTRIX_DEVICE_ID
ZECTRIX_API_BASE_URL
ZECTRIX_PAGE_ID
```

## 推送

```bash
# 查看 API Key 下的设备
python3 push_usage.py --list-devices

# 实时采集、生成并推送到 page 1（rotate/V1/V2 固定路由）
python3 push_usage.py

# 自动轮换设计并推送
python3 push_usage.py --design rotate

# 生成并推送第三版大数字仪表盘到 page 2
python3 push_usage.py --design big

# 推送已有图片
python3 push_usage.py --image ./api_usage.png

# 生成并校验，不连接 Zectrix
python3 push_usage.py --dry-run
```

自动生成模式每次都会先按设计覆盖 `preview/tmp_v1.png`（V1）、
`preview/tmp_v2.png`（V2）或 `preview/tmp_v3.png`（V3），再执行推送；
可以用 `--output` 指定其他路径。生成器直接输出 1-bit 黑白 PNG，与 E-Ink
面板实际显示一致；`push_usage.py` 仍保留 `--dither / --no-dither` 选项，
但只影响服务端对这张 1-bit 图片的后期处理，通常保持默认即可。

生产路由固定为：

```text
rotate / daily-grid / ring-gauge -> page 1
big                             -> page 2
```

因此 V3 使用 `--page-id 1` 会直接报错，避免生产任务把 V3 推到错误页面。

## 常驻运行（每 10 分钟）

脚本是单次运行程序，常驻运行通过 **systemd user timer + `run_usage.sh`**
实现，不需要额外的守护进程。生产机上的单元文件位于：

```text
~/.config/systemd/user/zectrix-usage.timer    # OnCalendar=*-*-* *:00/10:00
~/.config/systemd/user/zectrix-usage.service  # run_usage.sh --all-pages
```

管理命令：

```bash
# 启动 / 停止每 10 分钟的定时推送
systemctl --user start zectrix-usage.timer
systemctl --user stop zectrix-usage.timer

# 查看下次触发时间
systemctl --user list-timers zectrix-usage.timer

# 查看定时器 / 上一轮推送的状态（确认任务是否正常运行）
systemctl --user status zectrix-usage.timer
systemctl --user status zectrix-usage.service

# 手动触发一轮（等价于 smoke test）
systemctl --user start zectrix-usage.service

# 查看日志
journalctl --user -u zectrix-usage.service
```

`loginctl enable-linger $USER` 已开启，定时器在用户登出后仍然运行。
如果目标环境只有 cron 没有 systemd user session，也可以用 crontab 达到
同样效果：

```cron
*/10 * * * * /data/CODE/ZECTRIX/run_usage.sh --all-pages >> /data/CODE/ZECTRIX/zectrix-usage.log 2>&1
```

`run_usage.sh` 的行为保证：

- 每次任务使用 `flock` 防止上一轮未结束时重入；
- 生成图片后先写临时文件并校验，再原子替换 `preview/tmp_v*.png`；
- 对网络错误、超时、429 和 5xx 推送失败自动重试一次，等待 5 秒；
- 对认证类 4xx 不盲目重试；
- 两个 Provider 都失败时保留上一张有效图片。

`--all-pages` 模式在同一把 `flock` 锁内串行执行两次推送：先推 page 1
的 `rotate`（V1/V2 按日轮换），再推 page 2 的 `big`（V3 固定布局）。
单独运行时，runner 默认只推 page 1 的 `rotate`；需要单独推送 V3 到
page 2 时使用：

```bash
/data/CODE/ZECTRIX/run_usage.sh --design big
```
