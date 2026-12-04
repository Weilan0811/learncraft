# 真实生成样本

这些 JSON 文件来自 2026-12-03 的真实服务验收，主题为“数据库事务入门”，没有上传个人材料。样本保留完整的内容规格、预览、章节状态、素材引用和调用指标；运行日志从样本中移除。图片与音频本体由真实验收脚本生成，未复制进入测试目录。

| 文件 | 原任务 ID |
| --- | --- |
| `lecture.json` | `task_c50e2017f177` |
| `slide_deck.json` | `task_81479e876a2b`，章节恢复后成功 |
| `interactive_html.json` | `task_52776e400311` |
| `social_post.json` | `task_c9e7eb285f6a` |
| `podcast_script.json` | `task_617ac835234e` |
| `podcast_followup.json` | `task_52976004693f` 的真实对话规格，用于追问校验回归 |

文本使用 DeepSeek 服务，图片使用 APIMart 服务，语音使用百炼服务。模型名称与用量以样本的实际调用记录为准。

测试直接将样本交给正式数据模型、校验器、渲染器、数据库和 HTTP 查询接口，验证已有产物的处理与恢复。样本读取不替代供应商响应，也不作为重新生成的结果。供应商调用、进程中断及付费素材重试由 `backend/scripts/verify_*_live.py` 实际执行，验收结果见项目 `docs/quality-upgrade-verification.md`。
