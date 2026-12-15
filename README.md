\# 第二课堂 · 监控台



新余学院第二课堂平台的新活动监控 + 微信推送工具，带可视化 Web 控制台与原生桌面窗口，可打包为单文件 exe。



> ⚠️ 仅供个人学习研究使用，请遵守平台规则；使用后果由使用者自行承担。



\## 功能



\- \*\*监控核心\*\*：复刻平台加密协议（AES+RSA 签名）、全量扫描、增量去重、状态原子写与损坏备份、服务器校时、token 热更新

\- \*\*微信推送\*\*：PushPlus HTML 卡片，含活动阶段标签（🔥 报名中 / ⏳ 报名未开始 / 进行中 / 已结束）、合并推送、系统消息与活动推送双通道限流

\- \*\*Web 控制台\*\*：实时活动表（阶段/学时/报名窗口）、统计卡片、运行日志、推送记录、配置与 Token 管理（API 永不回显明文）

\- \*\*桌面版\*\*：pywebview 原生窗口、PyInstaller 单文件 exe、自定义图标、无黑窗、关窗即安全退出



\## 项目结构



| 文件 | 说明 |

| --- | --- |

| `monitor.py` | 监控核心（CLI 阻塞运行 / 线程嵌入两用） |

| `server.py` | Flask 后端：REST API + 托管控制台页面 |

| `index.html` | 可视化控制台前端 |

| `desktop.py` | 原生窗口启动器 / 打包入口 |

| `convert\_icon.py` | 图标 png → ico 转换工具 |

| `seen.json` `config.json` `token.txt` `monitor.log` | 运行期数据，均已 gitignore |



\## 快速开始



```bash

pip install -r requirements.txt



\# 模式1：纯命令行监控

python monitor.py



\# 模式2：Web 控制台（浏览器打开 http://127.0.0.1:8765）

python server.py



\# 模式3：原生桌面窗口

python desktop.py

```



Token 配置三选一：`config.json`（推荐）＞ 环境变量 `XYXY\_TOKEN` / `XYXY\_PUSHPLUS\_TOKEN` ＞ 脚本内硬编码；

运行期热更新：把新 token 写入同目录 `token.txt`（PushPlus 用 `pushplus.txt`），无需重启。



\## 配置参考（config.json，均可省略）



| 字段 | 默认 | 说明 |

| --- | --- | --- |

| `interval` | 60 | 轮询间隔秒 |

| `page\_size` / `max\_pages` | 20 / 10 | 分页参数 |

| `full\_scan` | true | 全量扫描（不依赖列表排序） |

| `push\_enabled` | true | 微信推送总开关 |

| `filter\_categories` | \[] | 只推这些类别，如 `\["思想道德素质","人文素质"]` |

| `min\_attend\_time` | 0 | 最低学时过滤 |



\## 打包单文件 exe



```bash

pip install pyinstaller

pyinstaller --onefile --noconsole --name MonitorConsole \\

&#x20; --add-data "index.html;." --collect-all webview --collect-all Crypto \\

&#x20; --icon=icon.ico desktop.py

```



产物 `dist/MonitorConsole.exe`，双击即用；`seen.json` 等数据文件生成在 exe 同目录。



\## 发布到 GitHub



1\. GitHub 新建\*\*空仓库\*\*（不勾选 README）；

2\. 本地推送：

&#x20;  ```bash

&#x20;  git init \&\& git add . \&\& git commit -m "feat: 第二课堂监控台 v1.0"

&#x20;  git branch -M main

&#x20;  git remote add origin https://github.com/<用户名>/<仓库名>.git

&#x20;  git push -u origin main

&#x20;  ```

3\. 打标签触发 Actions 自动构建并发布 Release：

&#x20;  ```bash

&#x20;  git tag v1.0.0 \&\& git push origin v1.0.0

&#x20;  ```



\## 常见问题



\- \*\*401\*\*：token 过期 → 更新 `token.txt` 自动生效，无需重启

\- \*\*推送失败\*\*：检查 PushPlus token / 额度，见 `monitor.log`

\- \*\*exe 图标不更新\*\*：Windows 图标缓存，改名 exe 或 `ie4uinit.exe -show`

\- \*\*端口占用\*\*：8765 被占时先关掉其他 server.py / desktop.py 实例



\## License



MIT

