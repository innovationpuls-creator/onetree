# 后端与网关、前端共用的内部契约

| 文件 | 谁读 | 约束什么 |
| --- | --- | --- |
| `grade-cases.json` | 后端 `tests/test_grade_contract.py`、网关 `test/profileContract.test.ts`、前端 `src/lib/profileContract.test.ts` | 文字年级到 `year_1`～`year_5` 的映射 |
| `chat-context.json` | 后端 `tests/test_student_state_api.py`、网关 `test/profileUpdate.test.ts` | `/internal/chat/sessions/{id}/context` 的字段；测验薄弱点在 `quiz_weaknesses`，不混进 `profile` |
| `mixed-source-courses.json` | 网关 `test/sourceMode.test.ts`、后端 `tests/test_source_mode_flow.py` | 无教材课与教材课混排的草案：`submitted_courses` 经网关校验得到 `accepted_courses`，后端再用它走完路径、大纲和正文 |
| `chat-agents.json` | 网关 `test/chat.test.ts`、前端 `src/lib/chatAgents.test.ts` | 对话流里的智能体名、显示名，以及画像、路径、大纲生成后的更新类型 |
| `textbook-tools.json` | 后端 `tests/test_textbook_reading_and_search.py`、网关 `test/textbookNavigation.test.ts` | 教材分级阅读与搜索四个内部接口（`chapters`、`chapter`、`section`、`search`）的字段 |

## 教材小节搜索

`published_total` 统计已发布教材。`searchable_total` 统计本次检索可查的教材，`semantic_total` 统计其中实际参与语义检索的教材。两者均按候选范围统计，与关键词有没有命中无关。

- `vector` 表示本次可查教材均使用当前模型的向量进行语义检索。
- `hybrid` 表示用当前模型的向量做语义检索，同时对只有全文索引或向量来自旧模型的教材按字面检索。两个结果列表各自排序，合并时交替取结果，从语义结果开始。每个教材的同一小节最多出现一次。`score` 是各自检索方式的得分。
- `full_text` 表示本次只按字面检索，`semantic_total` 为 0。

**译文是否可搜**：索引（全文和向量）只取小节原文，原文为空时才取译文。原文和译文同时存在时，译文不进入索引：只出现在译文里的词按字面匹配不到，向量也只由原文生成。

## 用户认证状态

`GET /internal/users/{user_uid}/auth-status` 返回账号是否存在、角色、启用状态和 `auth_version`。新签发 JWT 携带同名整数；未携带该字段的历史令牌按版本 0 验证。密码实际变更后版本递增，后端和网关均拒绝版本不一致的令牌。

## 测验答卷复习

读取 Forest 章节材料时可在 `quiz_id` 之外指定 `attempt_id`，对应前端 `active_question_context.attempt_id`。只有该学生、该测验且题目版本匹配的答卷可用于复习。指定的答卷无效时返回未提交状态，省略答卷 ID 时沿用最近一次答卷。编辑中的草稿不传测验或答卷 ID。
