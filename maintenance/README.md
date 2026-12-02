# 规则主库维护说明

本目录是**构建期数据**，只在改规则时使用。审剧本时不要读这里，审剧本读 `references/series/`、`references/rules/` 和两份短清单。

## 目录职责

| 文件 | 作用 |
|---|---|
| `rules-master.json` | 剧本规则唯一主库（当前 174 条）。只含剧本规则，不含备案、资质、平台运营、AI 成片标识、版权授权 |
| `source-registry.json` | 法源与版本登记册：文件全称、发布机关、日期、核验方式、待比对状态 |
| `patches/*.json` | 每次维护的审计补丁，记录补挂法源、改正文、新增规则及理由；已应用的补丁不要重复执行 |
| `../references/series/`、`../references/rules/` | 由主库 `emit` 生成的运行时细则，**不要手改** |
| `../references/series-checklist.md`、`short-checklist.md` | 人工维护的路由触发器；新增规则后需手动补触发信号，`check` 会校验每条挂载规则都能被路由到 |

## 命令

脚本默认路径就在本 skill 包内，任意工作目录都能跑，不需要传 `--master` / `--runtime-root`：

```bash
python skills/drama-script-review/scripts/rule_library.py check    # 一致性校验
python skills/drama-script-review/scripts/rule_library.py emit     # 主库 → W/S 细则
python skills/drama-script-review/scripts/rule_library.py apply --patch <patch.json>
```

`check` 会校验：主库与运行时编号一致、跨层正文一致、运行时与主库同步、法源登记册覆盖全部 `source_id`、短清单能路由所有挂载规则。

`build` 只在初始化时用，需要显式传 `--runtime-root`、`--legacy`、`--out`，不要用它覆盖已维护的主库。

## 主库结构

每条规则保留稳定 `rule_id`（`R-SV/DY/MP/REG-NNN`），包含：

- `status`：当前状态
- `title`、`body`、`judgment`：执行文本与判断要点
- `runtime`：挂载到哪些 W/S 文件及顺序
- `sources`：可挂多个法源，每个独立保存文件、条款、日期、链接、核验状态和 `original_text`
- `maintenance.history`：变更历史

同一内容出现在多份文件时**补挂 `sources`，不重复分配编号**。法源原文与合并后的执行文本分开保存，不要把合并文本冒充某份文件的原文。

## 使用者自行加规则

不需要读整个主库。告诉 agent 三件事即可：**要管什么内容**、**对应哪份法源（文件名 + 条款或日期）**、**该挂全剧还是单集**。

加一条规则实际是五步，少一步 `check` 就会报错：

1. 写一个 patch（下面的骨架），用 `apply` 应用；
2. 把新法源登记进 `source-registry.json` 的 `documents`（否则 `check` 报 `Sources missing from registry`）；
3. 在 `series-checklist.md` 或 `short-checklist.md` 对应小节补一行触发信号（否则 `check` 报 `not routed by ...`）；
4. `emit` 重新生成 W/S 细则；
5. `check` 确认全部通过。

```json
{
  "patch_id": "<主题>-<日期>",
  "date": "<YYYY-MM-DD>",
  "sources": {
    "<文件简称>-<日期>": {
      "source_id": "<文件简称>-<日期>",
      "document": "<法源全称>",
      "issuer": "<发布机关>",
      "clause_or_date": "<条款或日期定位>",
      "published_at": "<YYYY-MM-DD>",
      "effective_at": null,
      "url": "<链接或空字符串>",
      "retrieved_at": "<YYYY-MM-DD>",
      "verification": "<official_full_text | media_report | pending_original>",
      "original_text": "<原文，逐字>",
      "display": "<报告里显示的来源写法>"
    }
  },
  "actions": [
    {
      "op": "add_rule",
      "detail": "<为什么加这条，以及它的边界>",
      "rule": {
        "rule_id": "R-MP-043",
        "title": "<一句话规则名>",
        "body": ["<执行文本>"],
        "judgment": ["- <判断要点>"],
        "runtime": [{ "file": "rules/S13.md", "order": 6 }],
        "source_ids": ["<文件简称>-<日期>"]
      }
    }
  ]
}
```

`sources` 是**以 `source_id` 为键的对象**，不是数组；`actions` 里的 `source_ids` 从这些键里取。`display` 决定报告里“来源：”那一行怎么写，不填则退回 `document`。

四种可用 `op`：

| op | 用途 |
|---|---|
| `add_rule` | 确有新增内容，分配新编号 |
| `update_rule` | 修订已有规则的 `title` / `body` / `judgment` / `runtime` |
| `attach_source` | 内容已覆盖，只给已有规则补挂一份法源 |
| `update_sources` | 批量修正法源元数据（日期、核验状态等） |

**先判“已覆盖只补出处，确有增量才新增编号”**。法源原文未取得时，`verification` 标 `pending_original`，不要凭转引写 `original_text`。

## 当前状态（2026-12-02）

- 174 条剧本规则。全剧层 86 个挂载点，单集层 110 个挂载点，22 条跨层。
- 法源登记册 21 份文件，其中 18 份已支撑规则，3 份仅登记（2022/2024 两份通知与待比对的 2026-09-21 平台更新版）。
- 12 月 2 日新增 `R-REG-003`（宣扬歧视）和 `R-REG-004`（传授犯罪方法）。`R-DY-044`、`R-DY-045` 补充“校霸”判断要点，`R-SV-068` 补充美化控制伴侣的判断示例，`R-DY-049` 补入《微短剧发展管理办法》第二十八条及随稿推广文案的判断要点。另将 12 月 1 日总局通稿中与剧本有关的内容补挂至既有规则。

## 待处理

1. 抖音/红果动画创作建议 2026-09-21 更新版附件正文未取得，`DY-20260921` 仅登记 `pending_diff`，未覆盖 2026-04-07 版。
2. 2026-08-17 分类分层提示、2026-10-27 抖音 AI 剧公告仅有转引或索引日期，不得当成已确认现行文本。
3. 主库与运行时一致性是确定性检查；新规则的实际触发准确性仍需样本剧本实跑校准。
