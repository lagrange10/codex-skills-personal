---
name: ipad-agent-setup
description: 在 Windows 上重建通过 USB 让 Agent 读取 iPad 状态和截图的 pymobiledevice3 最小原型；用于换电脑后安装、连接、验证和判断触控支持。
---

# iPad Agent 环境重建

目标是让 Windows 上的 Agent 通过命令行读取已授权 iPad 的状态、截图，并在设备支持时执行点击。先做设备能力验证，不假设所有 iPadOS 都能触控。以下步骤不要求已有 Apple ID 登录。

## 安装与连接

1. 安装 Python 3 和 Apple 官方 **Apple Devices**（Microsoft Store）；Apple 设备服务负责 USB 通信。需要接受商店条款时由用户操作。用户偏好安装到 E 盘时优先使用 E 盘；Store 的安装位置由系统决定。
2. 用 USB 连接 iPad，解锁并在设备上选择信任此电脑。新建独立环境，示例路径可按机器调整：

   ```powershell
   py -m venv E:\Codex\ipad-agent-prototype\.venv
   $python = 'E:\Codex\ipad-agent-prototype\.venv\Scripts\python.exe'
   & $python -m pip install 'pymobiledevice3==11.63.1'
   & $python -m pymobiledevice3 usbmux list
   ```

   Windows 能看到 USB 设备但 `usbmux list` 报无法连接 usbmuxd 时，先检查 Apple Devices 和其设备服务；不要把 USB 驱动识别成功当成通信成功。
3. 在 iPad 的“设置 → 隐私与安全性 → 开发者模式”开启开发者模式；需要重启及设备确认时由用户完成。若入口未出现，可运行 `& $python -m pymobiledevice3 amfi reveal-developer-mode`。用 `& $python -m pymobiledevice3 mounter query-developer-mode-status` 核实。
4. 使用本 Skill 的 `scripts/ipad.py`，以其实际路径替换下例的 `$ipad`。截图需要设备解锁，路径可自行调整：

   ```powershell
   $ipad = '<本 Skill 目录>\scripts\ipad.py'
   & $python $ipad devices
   & $python $ipad screenshot E:\Codex\ipad-agent-prototype\screen.png
   ```

5. 需要测试触控时先运行 `& $python -m pymobiledevice3 mounter auto-mount`，再用 `& $python -m pymobiledevice3 developer core-device universal-hid-service list-connected` 查看服务。确认截图内容后，使用 `& $python $ipad tap <x> <y>` 点击；坐标是 0–65535 的屏幕归一化坐标。先选可安全验证的界面，截图对比点击前后，不以命令退出成功代替实际效果验证。

## 已验证边界

- 2026-11-25，Windows、Apple Devices、Python 3.14、pymobiledevice3 11.63.1 与 iPad Air 4 / iPadOS 18.7.8：USB 识别、开发者模式、截图和开发者镜像挂载成功。
- 同一设备虽列出 touchscreen 服务，点击实际报 `Screen streaming needs iOS 27.0 or later`。不能据此声称 iPadOS 18 支持触控；也不能仅凭服务存在就声称已控制成功。设备升级或工具更新后重新实测，不自动升级设备。
- 原型只封装设备列表、截图和点击；截图文件可能包含隐私，不提交到 Git。操作真实设备时遵守当前任务的授权和确认要求。
