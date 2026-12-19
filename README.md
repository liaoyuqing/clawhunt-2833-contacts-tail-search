# 联系人列表筛选与搜索：手机号尾号匹配与列表脱敏

S2-CRM-026（订单 #2833）的交付实现：`GET /api/crm/contacts` 在同一个接口内完成分页、多条件筛选、
关键词四分支识别、企业名称联表，以及手机号/邮箱脱敏。

- 技术栈：Python 3.11、FastAPI 0.115.6、SQLAlchemy 2.0.36、Alembic 1.14.0、psycopg 3.2.3、PostgreSQL 16（pg_trgm）、pytest 8.3.4
- 数据库：生产形态与验收环境为 PostgreSQL 16（实测 16.16）；`pytest` 默认用内存 SQLite 兜底，设置 `CRM_TEST_DATABASE_URL` 后整套用例改连 PostgreSQL 16，并先执行 Alembic 迁移
- 数据：仓库内出现的联系人、企业、手机号、邮箱全部为虚构数据，不含真实个人或企业信息

## 目录

```
app/                 FastAPI 应用（路由、查询构建、模型、脱敏、IAM 桩）
alembic/versions/    0001_contacts.py：建表 + right(mobile, 4) 表达式索引 + pg_trgm 索引
tests/               test_crm_contacts.py（50 条 AC 用例 + 1 条 PostgreSQL 专用用例）、load_5w_contacts.py（5 万条造数）
tests/reports/       AC1/AC2/AC3 的原始运行输出
scripts/             bench_pg.py（AC3 压测）、api_smoke.py（HTTP 冒烟）
docs/contacts-search.md  查询分支、脱敏、索引与过滤语义说明
docs/checks/         真实运行日志（pg16-alembic、pg16-pytest、pytest-sqlite、AC3 压测、冒烟）
```

## 安装

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 配置

全部配置只从环境变量读取，仓库中没有任何连接串或凭据。

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 是（部署时） | PostgreSQL 16 连接串，部署时由运行环境注入；未设置时使用本地 SQLite 文件，仅便于试用 |
| `DB_SCHEMA` | 否 | PostgreSQL schema；设置后引擎把 `search_path` 指向它，Alembic 也把版本表建在该 schema |
| `CRM_TEST_DATABASE_URL` | 否（仅 pytest） | 设置后测试夹具连接该 PostgreSQL 16 库并执行 `alembic upgrade head`；未设置时测试跑在内存 SQLite。连接串由运行环境注入，不入库 |

依赖的 S2-IAM 在本仓库中以桩实现（`app/iam.py`）：从 `X-Org-Id`、`X-User-Id`、`X-Role` 三个请求头取调用方身份，
缺少或非法的 `X-Org-Id` 返回 401。对接点时把 `get_principal` 换成 S2-IAM 的令牌校验即可，
路由层拿到的 `Principal.org_id` 会继续作为所有查询的强制隔离条件，接口与查询代码无需改动。

## 数据库迁移

```bash
# DATABASE_URL 由部署环境注入（仓库与日志中不出现连接串）
export DB_SCHEMA=contacts   # 可选
alembic upgrade head
```

迁移会创建 `companies`、`contacts`（含统一审计字段 `id/org_id/site_id/created_at/created_by/updated_at/deleted_at`），
并在 PostgreSQL 上启用 `pg_trgm`、创建 `ix_contacts_mobile_right4 ON contacts (right(mobile, 4))`、
`ix_contacts_name_trgm`（gin_trgm_ops）以及组织、企业、更新时间等常规索引。重复执行 `alembic upgrade head` 是空操作，
压测日志里的 `ALEMBIC_SECOND_RUN_EXIT=0` 就是这条幂等性的实测。

## 运行

```bash
uvicorn app.main:app --port 8000
# APP_BASE 指向实际监听地址
curl -H "X-Org-Id: a1111111-1111-4111-8111-111111111111" \
     "$APP_BASE/api/crm/contacts?q=8000&page=1&page_size=20"
```

`GET /healthz` 返回 `{"status":"ok"}`。

查询参数：`page`（默认 1）、`page_size`（默认 20，最大 100）、`company_id`、`member_identity`（可多值）、
`wechat_bind_status`（可多值）、`has_wechat`（`true` 等价于 `bound`）、`title_kw`、`created_from`、`created_to`、
`q`、`sort`（白名单 `name`、`-updated_at`、`company_name`，默认 `-updated_at`，白名单外 422）。

`q` 的四种识别分支：

| 输入 | 分支 | 匹配方式 |
| --- | --- | --- |
| 恰好 4 位数字 | 手机号尾号 | `right(mobile, 4) = q`，命中表达式索引，只做后缀匹配 |
| 含 `@` | 邮箱 | `lower(email) = lower(q)` 精确匹配 |
| 以 `+` 或数字开头且长度 ≥ 11 | 完整手机号 | 先规范化（去分隔符、去 +86），再按 `mobile_norm` 精确匹配 |
| 其他 | 姓名 | PostgreSQL 上 `name % q OR similarity(name, q) >= 0.25 OR name ILIKE %q%`；SQLite 上用 ILIKE 子串 |

脱敏规则（列表任何角色都只返回脱敏值）：

| 原文 | 返回值 |
| --- | --- |
| `13800008000` | `138****8000` |
| `Alice@Example.com` | `A****@example.com` |

## 测试

### PostgreSQL 16（验收方式，推荐）

测试夹具默认用内存 SQLite 兜底；设置环境变量 `CRM_TEST_DATABASE_URL` 后整套用例改连 PostgreSQL 16，
并在会话开始时执行 `alembic upgrade head`。迁移与测试日志都来自真实 PostgreSQL 16.16 实例。

```bash
# 由运行环境注入（仓库与日志中不出现连接串）
export CRM_TEST_DATABASE_URL=...   # PostgreSQL 16 连接串（含目标测试库名）
python -m pytest -v
```

会话级 PostgreSQL 夹具（`tests/conftest.py` 的 `pg_backend`）先执行并断言：
`alembic upgrade head` 退出码 0、服务端版本 16.x、`pg_trgm` 扩展已安装、`alembic_version` 等于脚本 head、
`contacts`/`companies` 表存在、`ix_contacts_mobile_right4` 的定义包含 `right(mobile, 4)`、
`ix_contacts_name_trgm` 为 `gin_trgm_ops`。每条用例前后只做
`TRUNCATE TABLE contacts, companies RESTART IDENTITY CASCADE`，不 drop 表、不 drop 库、不重置迁移版本。

最近一次 PostgreSQL 16.16 全量实跑（`docs/checks/pg16-pytest.log`，68 行完整输出，51 条用例逐条 PASSED）：

```
[CRM-TEST] backend=PostgreSQL server=16.16 pg_trgm=1.6 alembic=0001_contacts suffix_index=ix_contacts_mobile_right4 (right(mobile, 4))
======================== 51 passed in 86.68s (0:01:26) ========================
PYTEST_EXIT=0
```

Alembic 迁移日志 `docs/checks/pg16-alembic.log`（同一 PostgreSQL 16.16 库）：

```
$ python -m alembic upgrade head
ALEMBIC_UPGRADE_EXIT=0
$ python -m alembic current
0001_contacts (head)
ALEMBIC_CURRENT_EXIT=0
SERVER_VERSION=PostgreSQL 16.16 ...
PG_TRGM_EXTENSION_VERSION=1.6
ALEMBIC_VERSION_NUM=0001_contacts
TABLES=alembic_version,companies,contacts
RESULT: PASS
```

51 条用例中 50 条与首轮相同（AC1/AC2/排序/分页/权限/脱敏/软删除等），新增 1 条 PostgreSQL 专用用例
`test_postgres_trgm_similarity_and_tail_expression_index`：验证 `Alicia Gomze` 拼写错误由 pg_trgm
`similarity`（0.625 ≥ 0.25）命中而非 ILIKE 子串命中，并在该用例内灌入 8000 条虚构联系人、`ANALYZE`
后对 `q=8000` 的完整 SQL 做 `EXPLAIN`，断言计划出现 `Index Scan using ix_contacts_mobile_right4`、
`Index Cond` 含 `right(...)= '8000'`；用例结束由夹具 `TRUNCATE` 清空。

### SQLite 兜底（无需外部服务）

```bash
# 确保未设置 CRM_TEST_DATABASE_URL（且未设 DATABASE_URL）
python -m pytest -v
```

最近一次实跑（`docs/checks/pytest-sqlite.log`，70 行完整输出，`docs/checks/pytest.log` 为同一内容）：

```
[CRM-TEST] backend=sqlite (in-memory) server=n/a pg_trgm=n/a alembic=n/a (metadata.create_all) suffix_index=n/a
======================== 50 passed, 1 skipped in 1.15s ========================
PYTEST_EXIT=0
```

SQLite 是 PostgreSQL 的降级替身：`right(mobile,4)` 等价替换为 `substr(mobile,-4)`，姓名匹配只用 ILIKE 子串；
表达式索引与 `pg_trgm` 行为只在 PostgreSQL 16 日志中验证。

### AC1：q 的四种识别分支各有用例

证据文件 `tests/reports/ac1-query-branch.txt`（命令 `python -m pytest -v -k "branch"`，在 PostgreSQL 16.16 后端实跑，32 行完整输出）：

```
[CRM-TEST] backend=PostgreSQL server=16.16 pg_trgm=1.6 alembic=0001_contacts suffix_index=ix_contacts_mobile_right4 (right(mobile, 4))
===================== 15 passed, 36 deselected in 27.90s ======================
PYTEST_EXIT=0
```

覆盖：尾号命中、尾号不做前缀扫描（`q=1380` 为 0 条）、尾号跨组织隔离、邮箱大小写与整址匹配、
`+86`/纯数字/带空格三种完整手机号规范化、未知号码 0 条、10 位数字落到姓名分支、5 位数字不扫手机号、
拉丁姓名与中文姓名相似匹配、空白关键词返回全量。其中 `q=Alicia` 在 PostgreSQL 上按 pg_trgm 相似度
同时命中 `Alicia Gomez` 与 `Alice Chen`（similarity 0.286 ≥ 0.25），SQLite 兜底只命中子串
`Alicia Gomez`，用例按后端分别断言。

### AC2：响应 JSON 全列表无明文手机号与邮箱

证据文件 `tests/reports/ac2-masked-no-plaintext.txt`（命令 `python -m pytest -v -k "every_list_item or known_plaintext or seed_really or missing_contact or every_role or guard_"`，在 PostgreSQL 16.16 后端实跑，27 行完整输出）：

```
[CRM-TEST] backend=PostgreSQL server=16.16 pg_trgm=1.6 alembic=0001_contacts suffix_index=ix_contacts_mobile_right4 (right(mobile, 4))
===================== 10 passed, 41 deselected in 15.65s ======================
PYTEST_EXIT=0
```

`tests/guards.py` 用 `1[3-9]\d{9}`（可带 +86）与邮箱正则扫描整份响应 JSON；用例对全部列表项逐条断言
`mobile_masked`、`email_masked` 的格式，并对 member/admin/owner/guest 四种角色参数化重跑。
另外两条反向对照保证断言不会空转：种子库里确实存在明文原值，而把明文塞进 JSON 时正则必须报命中。

### AC3：5 万条虚构联系人下的尾号查询走表达式索引且 p95 < 150ms

证据文件 `tests/reports/ac3-tail-index-perf.txt`，完整日志 `docs/checks/ac3-pg-bench.log`。复现：

```bash
# CONTACTS_PG_URL 由运行环境注入（仓库与日志中不出现连接串）
export BENCH_SCHEMA=s2833
python tests/load_5w_contacts.py   # 仅造数，可选；bench 会自己清空 schema 后重灌
python scripts/bench_pg.py
```

最近一次运行（PostgreSQL 16.16，pg_trgm 1.6，5 万条虚构联系人，其中本组织 25000 条）：

```
ALEMBIC_EXIT=0
ALEMBIC_SECOND_RUN_EXIT=0
SEED_ROWS=50000 SEED_SECONDS=8.3
CONTACTS_TOTAL=50000 ORG_A=25000
TAIL_QUERY=0428 MATCHED_ROWS=5
EXPLAIN_INDEX_HIT=true
REVERSE_CONTROL_NO_INDEX_INDEX_HIT=false SEQ_SCAN=true
REVERSE_CONTROL_RESTORED_INDEX_HIT=true
DB_SAMPLES=200 DB_P50_MS=0.061 DB_P95_MS=0.088 DB_MAX_MS=0.130 THRESHOLD_MS=150
HTTP_SAMPLES=200 HTTP_INFO_P50_MS=112.79 HTTP_INFO_P95_MS=146.41 HTTP_INFO_MAX_MS=719.53
RESULT: PASS
```

尾号查询的原始执行计划（`EXPLAIN (ANALYZE, BUFFERS)`，截自同一份日志）：

```
Limit  (cost=27.63..27.63 rows=3 width=245) (actual time=0.061..0.063 rows=5 loops=1)
  Buffers: shared hit=9
  ->  Sort  (cost=27.63..27.63 rows=3 width=245) (actual time=0.060..0.061 rows=5 loops=1)
        Sort Key: contacts.updated_at DESC, contacts.id
        Sort Method: quicksort  Memory: 26kB
        Buffers: shared hit=9
        ->  Hash Left Join  (cost=4.17..27.60 rows=3 width=245) (actual time=0.042..0.050 rows=5 loops=1)
              Hash Cond: (contacts.company_id = companies.id)
              Buffers: shared hit=9
              ->  Index Scan using ix_contacts_mobile_right4 on contacts  (cost=0.29..23.72 rows=3 width=223) (actual time=0.011..0.017 rows=5 loops=1)
                    Index Cond: ("right"((mobile)::text, 4) = '0428'::text)
                    Filter: ((deleted_at IS NULL) AND (merged_into_id IS NULL) AND (org_id = 'a1111111-1111-4111-8111-111111111111'::uuid))
                    Buffers: shared hit=7
              ->  Hash  (cost=3.25..3.25 rows=50 width=54) (actual time=0.024..0.024 rows=50 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 13kB
                    Buffers: shared hit=2
                    ->  Seq Scan on companies  (cost=0.00..3.25 rows=50 width=54) (actual time=0.006..0.014 rows=50 loops=1)
                          Filter: (org_id = 'a1111111-1111-4111-8111-111111111111'::uuid)
                          Rows Removed by Filter: 50
                          Buffers: shared hit=2
Planning:
  Buffers: shared hit=119 read=1
Planning Time: 0.443 ms
Execution Time: 0.096 ms
```

三点说明：

1. p95 的判定项是服务端查询的 `Execution Time`（200 次采样，`DB_P95_MS=0.088`），对应 AC 里"尾号查询 p95"；
2. 脚本会先 `DROP INDEX` 再跑同一条 EXPLAIN 做反向对照——没有索引时计划退化为顺序扫描、索引命中判定为 false，
   证明"命中表达式索引"这条断言是可失败的；随后按 `pg_indexes.indexdef` 原样重建索引并再次确认命中；
3. `HTTP_INFO_*` 是进程内 HTTP 调用的端到端数字，本轮压测的数据库在远端、每次请求含连接预检、count、select 多个往返，
   该数字主要反映链路时延，因此只作参考、不参与 AC 判定；本轮 200 次采样的 HTTP p95 为 146.41ms。

## 合规与数据

- 仓库内不含平台密钥、数据库口令或任何认证请求头，也不含真实企业/个人信息；连接串只从 `DATABASE_URL`/`CONTACTS_PG_URL` 读取
- 压测与测试数据全部由脚本按序号生成（`Fictional Company 000`、`Fictional Contact 00000`、`139NNNNNNNN`、`userNNNNN@example.com`）
- 响应中的手机号与邮箱恒为脱敏值，SQL 中不 select 明文字段以外的任何敏感列

## 已知边界

- 默认 `pytest` 用内存 SQLite 兜底：`right(mobile,4)` 等价替换为 `substr(mobile,-4)`，`%`/`similarity` 降级为 ILIKE 子串；表达式索引与 pg_trgm 行为需设置 `CRM_TEST_DATABASE_URL` 在 PostgreSQL 16 上验证（`docs/checks/pg16-pytest.log`）
- PostgreSQL 的 pg_trgm 相似度分支会返回相似但非子串的姓名（如 `Alicia` 同时命中 `Alice Chen`，similarity 0.286 ≥ 0.25），SQLite 兜底只返回子串命中；两种行为已在测试中按后端分别断言
- 姓名相似度下限固定为 0.25，短中文姓名（2 字）依赖 `%` 运算符与 ILIKE 兜底，未做拼音/同音字匹配
- `page_size` 上限 100，超过返回 422；深分页未做游标优化
- IAM 为请求头桩，生产对接 S2-IAM 时需要替换 `app/iam.py` 的 `get_principal`