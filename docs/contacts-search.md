# 联系人搜索与脱敏实现说明

本文说明 `GET /api/crm/contacts` 的查询分支、过滤组合、排序与脱敏实现，以及这些规则对应的测试与压测证据。

## 1. 请求管线

```
GET /api/crm/contacts
  -> app/iam.py:get_principal       X-Org-Id / X-User-Id / X-Role 桩，缺 X-Org-Id -> 401
  -> app/routers/contacts.py        参数校验（sort 白名单、created_from <= created_to、page/page_size 边界），越界 -> 422
  -> app/queries.py:ContactFilters  组织隔离 + 软删除 + 合并记录过滤，再叠加各筛选条件
  -> build_count / build_select     count 与分页查询共用同一组 where 条件
  -> app/masking.py                 逐行脱敏后才进入响应模型
```

所有查询的第一条 where 恒为 `contacts.org_id = :principal_org`，并追加 `deleted_at IS NULL`、`merged_into_id IS NULL`；
企业名通过 `LEFT JOIN companies ON contacts.company_id = companies.id AND companies.org_id = contacts.org_id` 取，
避免跨组织串名。

## 2. 关键词 q 的四条分支

判定顺序固定，先命中先返回（见 `app/queries.py:q_condition`）：

1. `re.fullmatch(r"\d{4}", q)`：手机号尾号。表达式为 `right(mobile, 4) = q`（PostgreSQL），索引 `ix_contacts_mobile_right4`。
   只做后缀匹配，`q=1380` 这类前缀不会命中；`q=8000` 也不会退化成 `LIKE %8000%` 全表扫描。
2. `"@" in q`：邮箱。`lower(email) = lower(q)`，大小写不敏感、必须整址相等，`alice@example` 不命中。
3. `q` 以 `+` 或数字开头且长度 ≥ 11：完整手机号。先 `normalize_mobile`（去分隔符，`+86` 前缀且 13 位时去掉 86），
   再与写入时落库的 `mobile_norm` 精确比较。10 位数字（长度不足）落到第 4 条。
4. 其他：姓名。PostgreSQL 上 `name % q OR similarity(name, q) >= 0.25 OR name ILIKE %q%`，
   `%` 与 `similarity` 使用 `ix_contacts_name_trgm`（gin_trgm_ops），ILIKE 兜底短词与中文姓名；
   SQLite 兜底环境没有 pg_trgm，只用 ILIKE 子串；PostgreSQL 16 上由 `test_postgres_trgm_similarity_and_tail_expression_index` 与
   `test_branch_name_similarity_latin` 覆盖 pg_trgm 命中与两种后端的方言差异。

关键词会先 `strip()`；空白关键词视为未传，返回全量列表。

## 3. 过滤与排序

| 参数 | 语义 |
| --- | --- |
| `company_id` | 精确匹配企业 |
| `member_identity` | 多值 `IN`，重复参数展开 |
| `wechat_bind_status` | 多值 `IN` |
| `has_wechat=true` | 等价 `wechat_bind_status=bound`；与显式状态列表同时出现时取交集，交集为空则恒假 |
| `has_wechat=false` | 排除 `bound`（含状态为 NULL 的记录） |
| `title_kw` | `title ILIKE %kw%`，`%`/`_` 已转义 |
| `created_from` / `created_to` | 闭区间；倒置返回 422 |
| `sort` | 白名单 `name`、`-updated_at`（默认）、`company_name`；并列时用 `contacts.id` 兜底保证分页稳定；白名单外 422 |
| `page` / `page_size` | 1 起；`page_size` 默认 20、上限 100，越界 422 |

## 4. 脱敏

`app/masking.py` 只保留可展示的部分：

- 手机号：规范化后取前 3 位与后 4 位，中间统一 `****`，`13800008000 -> 138****8000`；
- 邮箱：只保留本地部分首字符与 `@` 后的域名（域名转小写），`Alice@Example.com -> A****@example.com`；
- 缺失值返回 `null`，不返回空串；非法邮箱（无 `@`）整体替换为 `****`。

响应模型 `ContactListItem` 中没有 `mobile`/`email` 明文字段，路由在构造响应前完成脱敏，
因此任何角色（member/admin/owner/guest）拿到的都是同一套脱敏值。

## 5. 证据索引

| 断言 | 用例/脚本 | 原始输出 |
| --- | --- | --- |
| 四分支各有用例 | `tests/test_crm_contacts.py -k "branch"` | `tests/reports/ac1-query-branch.txt` |
| 全列表无明文手机号/邮箱 | `tests/test_crm_contacts.py -k "every_list_item or known_plaintext or seed_really or missing_contact or every_role or guard_"` | `tests/reports/ac2-masked-no-plaintext.txt` |
| 5 万条下索引命中与 p95 | `scripts/bench_pg.py` | `tests/reports/ac3-tail-index-perf.txt`、`docs/checks/ac3-pg-bench.log` |
| 全量回归（PostgreSQL 16.16 + Alembic） | 设 `CRM_TEST_DATABASE_URL` 后 `python -m pytest -v` | `docs/checks/pg16-pytest.log`、`docs/checks/pg16-alembic.log` |
| 全量回归（SQLite 兜底） | 未设 `CRM_TEST_DATABASE_URL` 时 `python -m pytest -v` | `docs/checks/pytest-sqlite.log` |
| HTTP 冒烟 | `python scripts/api_smoke.py` | `docs/checks/api-smoke.log` |