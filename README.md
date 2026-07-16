# Cloud Drive Toolkit

三个网盘的 CLI 工具集：**115网盘**、**夸克网盘**、**光鸭云盘**

支持扫码登录、文件上传/下载/搜索/管理，全部通过命令行操作。

## 功能

| 功能 | 115 | 夸克 | 光鸭 |
|:----|:---:|:----:|:----:|
| 扫码登录 | ✅ | ❌ | ❌ |
| Cookie 登录 | ✅ | ✅ | ✅ (Token) |
| 列目录 | ✅ | ✅ | ✅ |
| 创建文件夹 | ✅ | ✅ | ✅ |
| 上传文件 | ✅ | ❌ | ❌ |
| 搜索文件 | ✅ | ❌ | ❌ |
| 离线下载 | ✅ | ❌ | ❌ |
| 获取下载链接 | ✅ | ❌ | ❌ |

## 快速开始

### 安装依赖

```bash
pip install py115 oss2
```

### 配置凭证

方式一：环境变量
```bash
export PAN115_COOKIE="UID=xxx; CID=xxx; KID=xxx; SEID=xxx"
export QUARK_COOKIE="__pus=xxx; __uu=xxx; ..."
export GUANGYA_ACCESS_TOKEN="xxx"
```

方式二：存到 `~/.hermes/.env`（Hermes Agent 用户）

方式三：115 扫码登录（推荐，无需手动提取 Cookie）
```bash
python3 drive_api.py 115-qrcode-wait 120
```

### CLI 命令速查

```bash
# 检查凭证
python3 drive_api.py check

# 115 文件操作
python3 drive_api.py 115-ls [cid]              # 列目录
python3 drive_api.py 115-search <关键词>        # 搜索文件
python3 drive_api.py 115-mkdir <父CID> <名称>   # 创建文件夹
python3 drive_api.py 115-upload <路径> [CID]    # 上传文件
python3 drive_api.py 115-offline <磁力链接>     # 离线下载
python3 drive_api.py 115-dl <文件ID>            # 获取下载链接

# 夸克
python3 drive_api.py quark ls [pdir_fid]
python3 drive_api.py quark mkdir <pid> <name>

# 光鸭
python3 drive_api.py guangya ls [parent_id]
python3 drive_api.py guangya mkdir <pid> <name>
```

## 架构说明

115 模块采用**双层架构**：

1. **原生 HTTP API**（优先）— 基于 `urllib` 直调 `webapi.115.com`，覆盖所有基础操作
2. **py115 SDK**（上传加密通道）— 仅在上传时使用 py115 的 lowlevel `Client` + EC 加密

上传流程：`获取upload_info → py115 EC加密初始化 → OSS token → oss2 SDK上传到阿里云OSS`

夸克和光鸭模块使用 curl 直调各自 API。

## 文件结构

```
cloud-drive/
├── drive_api.py      # 主脚本
├── requirements.txt  # Python 依赖
├── README.md         # 本文件
└── LICENSE
```

## 已知限制

- 115 标签管理（`115-labels`）因 py115 SDK `LabelColor` 枚举 Bug 暂不可用
- 夸克/光鸭仅支持列出目录和创建文件夹
- 所有网盘均不支持文件内容搜索（仅按文件名搜索）

## License

MIT
