import json
from pathlib import Path

from app.generators.social_post_generator import SocialPostGenerator
from app.schemas.specs import ImageSlotPlan
from app.schemas.specs.social_post import ImageSlot, WechatArticleDraft, WechatBriefOutline
from app.schemas.state import ContentGenerationState, RetrievedChunk


PROMPT_ROOT = Path("backend/app/prompts")


def test_social_post_prompt_templates_accept_runtime_variables() -> None:
    payload = {
        "user_request": json.dumps({"topic": "agent workflow"}, ensure_ascii=False),
        "generation_options": json.dumps({"language": "zh-CN"}, ensure_ascii=False),
        "retrieved_chunks": json.dumps([{"id": "chunk_1", "content": "workflow notes"}], ensure_ascii=False),
        "outline": json.dumps({"topic": "agent workflow"}, ensure_ascii=False),
        "draft": json.dumps({"meta": {"title": "agent workflow"}}, ensure_ascii=False),
    }
    prompt_paths = [
        PROMPT_ROOT / "planner" / "social_post_outline.md",
        PROMPT_ROOT / "generator" / "social_post_draft.md",
        PROMPT_ROOT / "generator" / "social_post_image.md",
    ]

    for path in prompt_paths:
        formatted = path.read_text(encoding="utf-8").format(**payload)
        assert "agent workflow" in formatted
        assert "{user_request}" not in formatted
        assert "{{ user_request }}" not in formatted


def test_social_post_prompts_embed_wechat_writing_standards() -> None:
    outline_prompt = (PROMPT_ROOT / "planner" / "social_post_outline.md").read_text(encoding="utf-8")
    draft_prompt = (PROMPT_ROOT / "generator" / "social_post_draft.md").read_text(encoding="utf-8")
    image_prompt = (PROMPT_ROOT / "generator" / "social_post_image.md").read_text(encoding="utf-8")

    for text in (outline_prompt, draft_prompt, image_prompt):
        assert "docs/general.md" in text
        assert "docs/wechat.md" in text

    outline_markers = [
        "问题链",
        "讲清楚问题",
        "搭出结构",
        "给出判断",
        "标题党",
    ]
    for marker in outline_markers:
        assert marker in outline_prompt

    draft_markers = [
        "技术博主的个人分享",
        "不是教材，也不是产品文档",
        "每段 3-5 行",
        "不要超过 5 行",
        "标题建议控制在 20 字以内",
        "digest",
        "不要写“以上就是关于 X 的完整梳理”",
        "不要写“希望这篇文章能帮你建立起更系统的认知”",
        "结尾不是总结，是收束",
        "只给结论，不给推导过程",
        "引用外部观点后，要说明本文如何理解和使用该观点",
        "不要把论文摘要、产品介绍或新闻稿直接改写成文章",
        "一篇文章最多 1 条",
    ]
    for marker in draft_markers:
        assert marker in draft_prompt

    image_markers = [
        "公众号封面图",
        "推荐 2.35:1",
        "每 600-800 字配一张",
        "配图要承担解释功能",
        "避免纯装饰性插图",
    ]
    for marker in image_markers:
        assert marker in image_prompt








def test_prompt_builder_preserves_request_and_generation_options():
    from tests.generated_examples import generated_state
    state = generated_state("social_post")
    prompt = SocialPostGenerator()._prompt("planner", "social_post_outline.md", state)
    assert state.context.request.topic in prompt
    assert state.context.request.user_prompt in prompt
