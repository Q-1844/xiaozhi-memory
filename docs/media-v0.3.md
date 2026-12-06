# 小智 V0.3 图片与音乐

## 服务入口与调用顺序

原入口仍是 `mcp_pipe.py memory_server.py`，现有的 `.github/workflows/mcp.yml` 文件、`main` ref、`minutes` 输入和 `XIAOZHI_MCP_ENDPOINT` Secret 沿用。V0.3 只在同一个 FastMCP 服务注册一个查询工具。检索使用 Actions 启动时 checkout 的目录快照，读取媒体不使用 GitHub Token；由 GitHub Raw 单独传输。

| 工具 | 参数 | 结果 |
|---|---|---|
| `find_media` | `query` 可省略，最多 120 字符。 `kind` 可省略，枚举 `all/image/audio` | 至多 5 条匹配，含资源元数据、浏览器预览及设备参数。精确名称优先。 |
| `self.media.open` | `url` 字符串，`bytes` 整数，`sha256` 字符串 | 调用时原样传入命中的 `device_arguments`。返回 `accepted` 即已接收。 |
| `self.media.status` | 无 | 返回最近的下载、排队、显示、播放、完成、停止或错误状态。 |
| `self.media.stop` | 无 | 取消下载或音频队列，关闭预览。喇叭可有一个音频帧和 I²S 缓冲的尾音。 |

用户只请求查找时，回复检索结果。用户要求显示或播放时，查询对应类型再调用设备端工具。小智的设备端工具列表中出现 `self.media.*` 后才能执行。安装候选版之后，还需验证官方智能体能串联两个工具来源。

## 媒体规格与更新

| 内容 | 浏览器预览 | 设备文件 |
|---|---|---|
| 海边灯塔 | JPEG，240 × 240，17,742 B | RGB565 小端，115,200 B |
| 海边晨光 | Ogg Opus，单声道，9.60 秒有效音乐，34,362 B | 16 kHz 单声道 Opus P3，161 个 × 60 ms 帧，34,454 B |

使用 `scripts/generate_demo_media.py` 重建试验素材。生成环境需要 Pillow 13 和支持 libopus 的 FFmpeg。脚本从已提交的 JPEG 量化出 RGB565，按原创旋律和和弦合成 PCM，再用 FFmpeg 和 libopus 编码。预览 Ogg 含 Opus 首尾裁剪信息，设备版 P3 的帧时间为 9.66 秒。不同 FFmpeg、libopus 或 Pillow 版本生成的字节可能有差异，脚本会更新真实摘要。

以后可在 `media/images/` 或 `media/audio/` 添加符合上述规格的文件，并在 `media/catalog.json` 添加唯一 ID、中文别名、尺寸或时长、字节数及 SHA-256。音频当前上限 12 秒、96 KiB。图像固定 240 × 240。新增兼容资源无需改动设备代码。提交和发布后，下一次启动现有桥接服务时即加载新版索引。用 `python scripts/verify_media.py --commit <已发布提交SHA>` 对 GitHub Raw 实际 GET 的内容做校验。

## 固件候选与边界

候选来自 [官方 v1.8.2](https://github.com/78/xiaozhi-esp32/releases/tag/v1.8.2)（`b031a829c0890bd05c37474375921ccd7a243a5c`）、ESP-IDF v5.4.2 和开发包中的历史 Launcher。官方该板源码为 ST7789 和 24 kHz I²S simplex 音频，开发包曾提到 ES8311，实际已装自定义版本的音频硬件配置仍待比对。候选 Launcher 从 NVS 的 `gh_launcher/pat` 读取凭据。上传的开发包和公开仓库均未提供已装自定义固件的最终源码；候选版兼容性须经实机确认。

- 资源 URL 固定在本项目的 GitHub Raw 路径与提交 SHA。设备校验 TLS 证书、HTTP 状态、长度、SHA-256 和音频帧结构。无授权头和重定向。下载在独立任务完成，数据放到 PSRAM。
- 图片使用 LVGL 全屏层，维持 15 秒，唤醒或停止也可关闭。音频等待本轮 TTS 结束或进入空闲，复用现有 PCM 输出队列并隔离 Opus 解码状态。设备唤醒、开始新对话或收到网络错误时终止相应媒体。当前音频整段有界下载，未来长音频可复用现有排队机制并替换为流式校验、拆帧和有界缓冲。
- 固件构建由新增的 `media-ci.yml` 读取公开上游，应用固定补丁，再构建 app。候选依赖清单移除征辰板不使用且已无法从 Registry 解析的旧 `espressif2022/image_player` 组件。
- 候选沿用官方 16 MiB v1 分区，产物只交付应用程序。启动仍获取原厂服务配置和激活信息，关闭自动安装远端固件。已装设备的精确配置、应用镜像启动、屏幕色序、Wi-Fi 峰值、物理听音、旧 NVS 及唤醒回归都需要设备验收。本次未触发 OTA。

## 语音验收句

仍运行现有版时可说「小智，启动 GitHub 服务」以及「小智，列出我的记忆」。V0.3 桥接发布并重新启动后可说「小智，查一下 GitHub 里的测试图片和测试音乐」。设备端工具可见后再说「小智，把海边灯塔显示在屏幕上」和「小智，播放海边晨光」。音乐播放时再次唤醒可以用来验证中断和恢复对话。
