# 病虫害平台后端

后端按功能分为接口、图像识别、对话、用户账号、Jev 检查、知识库和公共组件。所有模块由同一个 FastAPI 服务加载，前端继续使用原有接口地址。

## 目录

```text
RearEnd/
├── API/                        HTTP 接口
│   ├── main.py                 应用创建、服务初始化及路由注册
│   ├── dependencies.py         获取识别和对话服务
│   ├── product_recommendations.py  根据会话附加或查询商品推荐
│   ├── errors.py               统一错误响应
│   ├── middleware.py           上传大小限制
│   └── routes/
│       ├── health.py           健康检查
│       ├── recognition.py      图片识别、类别列表及结果图片
│       ├── chat.py             创建会话及发送问题
│       ├── guidance.py         引导追问、补充信息及状态恢复
│       ├── knowledge.py        知识库列表、搜索及详情
│       ├── products.py         农资目录、分类和图片
│       └── users.py            注册、登录、个人资料及管理员用户管理
├── Chat/                       智能对话
│   ├── service.py              首轮分析、多轮对话及知识复用
│   ├── guidance.py             根据候选与补充信息更新问题及建议
│   ├── guidance_schemas.py     引导请求、问题和响应结构
│   ├── deepseek.py             DeepSeek 请求与响应处理
│   ├── store.py                离线 SQLite 测试存储
│   └── mysql_store.py          MySQL 会话、逐条消息及识别记录
├── Jev/                        TypeSafe Jev 检查
│   └── guard.py                话题、问答、知识价值及适用性检查
├── Knowledge/                  长期知识库
│   ├── service.py              知识整理、复核及检索流程
│   ├── store.py                离线 SQLite 存储、去重及全文搜索
│   ├── mysql_store.py          MySQL 知识存储与中文全文检索
│   └── schemas.py              知识条目与判断结果的数据结构
├── Common/                     跨模块公共组件
│   ├── config.py               环境配置及路径解析
│   ├── database.py             共享 MySQL 连接池、事务及时间转换
│   ├── schemas.py              识别、对话及检查结果的数据结构
│   └── errors.py               公共业务异常
├── Users/                      用户账号
│   ├── store.py                离线 SQLite 用户测试存储
│   ├── mysql_store.py          MySQL 用户、资料及登录会话
│   ├── security.py             密码哈希与凭证摘要
│   └── schemas.py              账号与资料请求、响应结构
├── Shop/                       农资目录
│   ├── mysql_catalog.py        MySQL 商品、分类、规格和图库
│   ├── catalog.py              目录验证、筛选及离线数据读取
│   ├── recommendations.py      根据最新作物、病因及管理建议匹配商品
│   ├── recommendation_schemas.py  商品推荐响应结构
│   └── data/images/            已采集商品图片
├── Visual/                     图像识别及现有运行资源
│   ├── recognition/
│   │   ├── service.py          叶片检查、分类、结果保存及会话初始化流程
│   │   ├── recognizer.py       YOLO 病虫害分类
│   │   ├── leaf_gate.py        CLIP 叶片检查
│   │   ├── images.py           图片解码及结果图片生成
│   │   ├── labels.py           中文类别映射
│   │   ├── postprocess.py      分类排序与 Python 回退
│   │   └── _native.*           已编译的 C++ 排序扩展
│   ├── config/                中文类别与叶片检查提示配置
│   ├── cpp/                   C++ 源码
│   ├── tools/                 叶片模型下载工具
│   ├── storage/               原有数据库、结果图片及运行缓存
│   ├── .env                   原有环境配置
│   ├── .venv/                 原有 Python 环境
│   ├── setup_native.py        C++ 扩展构建配置
│   └── build_native.ps1       C++ 扩展编译入口
├── docs/
│   ├── BACKEND_API.md         接口、模型及配置详细说明
│   ├── USERS_API.md           用户接口及前端接入说明
│   ├── DATABASE_DESIGN.md     12 张表的设计及关系图
│   ├── MYSQL_MIGRATION.md     MySQL 接入、备份和验证记录
│   ├── GUIDANCE_API.md        引导问题、补充回答及前端调用流程
│   ├── PRODUCT_RECOMMENDATIONS_API.md  病因商品推荐及刷新接口
│   ├── sql/                   初始建表定义
│   └── verification/          历史模型验证记录
├── model/                     YOLO 与 CLIP 模型权重
├── tests/                     接口及各功能模块的回归测试、图片样例
├── tools/                     数据迁移和部署工具
│   ├── migrate_mysql.py       从 SQLite 和商品 JSON 迁移至空 MySQL 库
│   ├── migrate_user_roles.py  备份并迁移现有 MySQL 用户角色
│   └── bootstrap_admin.py     从已有账号设置首个管理员
├── requirements.txt           运行依赖
├── requirements-dev.txt       开发与测试依赖
├── pytest.ini                 根目录测试配置
├── run.py                     统一 Python 启动入口
└── start.ps1                  统一 PowerShell 启动入口
```

原 `Visual/app` 中的业务代码已移入对应功能目录，旧兼容入口、重复的启动与依赖文件、编译缓存和测试临时目录已清理。应用入口为 `API.main`，开发时直接修改对应功能目录中的实现。

## 启动

正式后端运行在 `remote_1`，鸿蒙前端默认连接 `https://agri.170-106-137-89.sslip.io`。后端改动须部署到 `remote_1` 后才会在线上生效。HTTPS 配置见 [部署文档](docs/HTTPS_DEPLOYMENT.md)。

农资商城支持服务端订单和模拟支付收银台，订单及支付流水持久化保存，不产生实际扣款。接口见 [订单与模拟支付](docs/ORDERS_API.md)。

需要在本机调试时，可在 PowerShell 中进入 `RearEnd`，执行：

```powershell
.\start.ps1
# 同一局域网内的手机访问：
.\start.ps1 -Lan
# 开发时监视各功能目录的代码变化：
.\start.ps1 -Reload
```

也可以直接使用现有 Python 环境：

```powershell
.\Visual\.venv\Scripts\python.exe .\run.py
```

启动统一使用根目录的 `start.ps1` 或 `run.py`。默认地址为 `http://127.0.0.1:8000`，接口文档位于 `/docs`，健康检查位于 `/health`。

## 配置与数据

配置统一由 `Common/config.py` 读取。`.env` 继续使用 `Visual/.env`，系统环境变量优先。相对路径继续以 `Visual` 为基准，因此已有模型路径、结果图片和数据库设置无需改动。

- 模型：`model/best.pt`、`model/clip_leaf_gate/`。
- 识别结果：`Visual/storage/results/`。
- 用户、登录、识别、聊天、知识和农资目录：远程 MySQL `plant_health`，共 12 张表。
- 原 SQLite 数据库保留为迁移来源和离线测试存储；实际运行由 `DATABASE_BACKEND=mysql` 选择 MySQL。
- 商品图片仍在 `Shop/data/images/`，数据库保存图库路径与元数据。
- 配置示例：`Visual/.env.example`。

模块与接口、模型行为的详细说明见 [后端接口说明](docs/BACKEND_API.md)。

植物问题引导使用 `POST /api/v1/chat/guidance`：传入识别/会话 ID 生成最多 3 个追问，再携带 `revision` 和 `answers` 提交补充，返回更新的问题、分析及建议。状态和已回答信息保存在会话中，GET 可在重启后恢复。字段和调用示例见 [引导接口说明](docs/GUIDANCE_API.md)。

后端 0.10.0 为引导问答、普通聊天及识别首轮分析增加 `recommendations`，默认从实际商品目录匹配最多 3 件商品，随最新分析及补充作物更新。也可通过 `GET /api/v1/products/recommendations` 单独刷新。推荐返回完整商品和匹配理由，无匹配或信息不足时返回空列表，不额外调用 AI。字段、状态及接入示例见 [商品推荐接口说明](docs/PRODUCT_RECOMMENDATIONS_API.md)。

农产品行情接口为 `GET /api/v1/market-prices`，支持 `scope=national`（农业农村部监测日报）和 `scope=beijing`（北京新发地市场公开报价），可通过 `query` 查询名称，后者支持 `page` 翻页。行情返回来源、原始报价日期和单位；北京数据是单个批发市场价格，不能视为全国价格。来源不可用时返回明确错误，已有内存缓存则标记为过期缓存。具体限制和数据来源见 [行情接口说明](docs/MARKET_PRICES_API.md)。

用户注册、登录、退出、个人资料及管理员用户管理接口见 [用户接口说明](docs/USERS_API.md)。`users.role` 区分 `user` 和 `admin`，注册默认普通用户，后台由管理员查看用户与修改角色。本地 `.env` 已配置远程数据库的专用应用账号和 TLS。MySQL 模式启动时校验表结构，连接失败不会回退到 SQLite 或 JSON。连接密码仅保存在被 Git 忽略的 `.env` 中。

数据库架构见 [数据库设计](docs/DATABASE_DESIGN.md)，本次迁移、备份和验证记录见 [数据库接入记录](docs/MYSQL_MIGRATION.md)。新增部署需先由数据库管理员执行 `docs/sql/plant_health_schema.sql`，再为业务库配置专用的 SELECT/INSERT/UPDATE/DELETE 账号。

迁移工具默认只检查原始数据，显式加 `--apply` 后备份并导入空目标库：

```powershell
.\Visual\.venv\Scripts\python.exe -m tools.migrate_mysql
.\Visual\.venv\Scripts\python.exe -m tools.migrate_mysql --apply
```

目标库已有数据时，工具拒绝覆盖。日常启动无需再次迁移。

## 短信验证码登录

已注册用户用账号密码登录后，在「我的 → 我的服务 → 登录手机号」输入中国大陆手机号，填写短信验证码和当前密码完成绑定或换绑。下次在登录页选择「短信验证码登录」即可进入原账号。历史资料中的联系电话不会自动成为登录手机号。

服务端使用阿里云号码认证 PNVS。在 `Visual/.env` 中按照 `Visual/.env.example` 设置 `SMS_ACCESS_KEY_ID`、`SMS_ACCESS_KEY_SECRET`、`SMS_SIGN_NAME` 和 `SMS_TEMPLATE_CODE`，随后重启服务。使用可以调用 `dypns:SendSmsVerifyCode`、`dypns:CheckSmsVerifyCode` 的 RAM 凭据，选择控制台配套的赠送签名和含 `code`、`min` 参数的验证码模板。生产客户端通过 HTTPS 访问后端。[阿里云短信认证接入文档](https://help.aliyun.com/zh/pnvs/developer-reference/the-server-integration-1)

SQLite 启动时自动建立登录手机号唯一索引。已有 MySQL 库在启用短信登录前执行一次 [登录手机号迁移](docs/sql/add_login_phone.sql)，新库直接使用完整建表脚本。验证码有效期为 5 分钟，每次最多校验 5 次，同一号码 60 秒后可重发。短信请求状态和限额保存在 `CHAT_DB_PATH` 同目录的 `sms.sqlite3`，同一部署的服务进程共用此文件。接口测试使用隔离的短信网关，运行 `python -m pytest tests/test_sms_login.py` 即可验证绑定和登录。

## 验证

在 `RearEnd` 中执行：

```powershell
.\Visual\.venv\Scripts\python.exe -m pytest -q
```

常规测试使用隔离的 SQLite、模拟的 DeepSeek 与 Jev 请求。MySQL 集成测试需要单独准备 `plant_health_test_*` 临时库，通过 `MYSQL_TEST_DB` 指定，并运行 `pytest tests/test_mysql.py`；未配置时自动跳过。真实图片识别测试需设置 `YOLO_TEST_REAL_MODEL=1`，会使用本地 YOLO 和 CLIP 权重。

如果系统临时目录没有访问权限，可以将测试临时目录指定为项目内一个未使用的目录：

```powershell
New-Item -ItemType Directory -Path .\test-output -Force | Out-Null
.\Visual\.venv\Scripts\python.exe -m pytest -q --basetemp=.\test-output\run-1
```

`--basetemp` 目录仅用于测试临时数据。执行测试时 pytest 会清空该目录，请勿指定业务数据目录。

C++ 编译方式为 `.\Visual\build_native.ps1`，编译输出位于 `Visual/recognition/`。依赖安装与测试统一使用根目录的依赖文件和测试配置。

整理前的源码备份保存在 `.reorganization-backup/before-modules-20261005-171328.zip`。

2026-10-05 目录整理验证：152 项常规回归测试通过，另已通过需要手动开启的真实模型识别测试；整理前后完整 OpenAPI 定义一致，原有环境配置、模型和数据库文件摘要一致，C++ 扩展已成功重新编译。

2026-10-08 MySQL 接入验证：223 项常规回归、10 项真实 MySQL 集成和 1 项真实模型与 MySQL 测试通过。迁移数据和详细验证记录见 [数据库接入记录](docs/MYSQL_MIGRATION.md)。
