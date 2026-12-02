# 桌前灯带助手（半成品备份）

一个 Windows 桌面助手，用电脑自带的蓝牙控制米家生态的 JJZ 灯带（佼佼者 JJZ-240W-24V，型号 `jjz.light.wy0a01`）。

> 这是 2026-12-02 的源码备份，项目进行到阶段 23。没有做安装包，也没有在其他电脑上验证过，换一台电脑不保证能直接运行。

## 已实现的功能

- **蓝牙直连**：断电后能自动重连；每次写入后都会读回核对结果。
- **自动场景**：根据时间、天气、前台程序（游戏、观影、学习工作）、锁屏/息屏和离席切换灯光。
- **文字和语音指令**：
  - 常用说法由本机规则直接解析，其他说法交给本地 Ollama 上的 Qwen（`qwen3.5:0.8b` / `qwen3.5:9b`）理解。
  - 语音由本地 SenseVoice 识别。全局快捷键按住录音，松开后自动发送。
  - 关灯定时支持秒数、分钟和具体钟点。
- **观影识别**：配套一个 Edge 浏览器扩展（`work/desk-light-browser`），只监听本机 `127.0.0.1:39864`。
- **托盘和单实例**：主窗口可以收进托盘，同一时间只允许运行一份。日志只记录事件名和异常类型。

## 目录

| 路径 | 内容 |
|---|---|
| `work/desk_light/` | 主程序 |
| `work/desk_light/_vendor/` | 蓝牙协议实现（MIT 许可，见目录内的 `LICENSE`） |
| `work/launch_desk_light.py` | 程序入口，支持 `--preview <png>` 生成离线界面截图 |
| `work/try_jjz_direct.py` | 首次或重新取得蓝牙授权的脚本（使用 mijiaAPI 和米家 Windows 客户端的设备缓存） |
| `work/test_desk_light_*.py` | 离线测试（用替身设备，不连蓝牙） |
| `work/desk-light-requirements*.txt` | 依赖清单：总清单引用基础、语音、授权三份分组清单 |
| `work/desk-light-browser/` | Edge 观影识别扩展 |
| `work/jjz_light_panel.py`、`probe_jjz_ble.py`、`verify_desk_light_*.py` | 早期的控制面板和真机检查脚本 |
| `outputs/*.cmd` | Windows 启动脚本 |
| `outputs/桌前灯带项目交接.txt` | 项目交接记录：需求、设备实测、阶段历史 |

## 没有放进仓库的内容

以下文件只留在本机，没有上传：

- **蓝牙授权和本机配置**：`jjz-ble-authorization.dpapi`（DPAPI 加密，换一个 Windows 用户就不能用）、`jjz-ble-device.txt`、`desk-light-settings.json`
- **日志**：日志文件和会话锁文件
- **账号相关**：米家账号缓存
- **语音模型和录音**：SenseVoice 模型 `model.int8.onnx` / `tokens.txt`，以及测试录音
- **运行环境**：Python 虚拟环境、uv 工具链和 Ollama 模型

## 在新电脑上恢复（未验证）

1. 准备 Windows 和 Python 3.11，安装依赖：
   ```powershell
   python -m venv work\light-ble-venv
   work\light-ble-venv\Scripts\pip install -r work\desk-light-requirements.txt
   ```
2. 下载 Hugging Face 上 `csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17` 模型库里的 `model.int8.onnx` 和 `tokens.txt`，放进 `work\desk-light-voice\`。
3. 安装 Ollama，拉取需要的 Qwen 模型。
4. 安装并登录米家 Windows 客户端，在里面打开一次这盏灯，然后运行 `work\try_jjz_direct.py` 取得授权。
5. 双击 `outputs\桌前灯带智能控制.cmd` 启动。

## 离线测试

```powershell
$env:DESKLIGHT_DATA_DIR = "$PWD\review-data"
$env:QT_QPA_PLATFORM = 'offscreen'
work\light-ble-venv\Scripts\python.exe -B -X utf8 -m unittest discover -s work -p 'test_desk_light_*.py'
```

备份时的结果：87 项全部通过（Python 3.11.18）。

## 许可

`work/desk_light/_vendor/` 采用 MIT 许可。其余代码暂未选择开源许可。
