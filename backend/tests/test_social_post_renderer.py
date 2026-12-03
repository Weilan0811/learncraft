from app.renderers.social_post_renderer import SocialPostRenderer, to_wechat_claw_article
from app.services.wechat_claw_renderer import WechatClawRenderer
from tests.generated_examples import generated_state


def test_real_article_image_slots_bind_to_their_saved_positions():
    spec = generated_state("social_post").content_spec
    article = to_wechat_claw_article(spec)
    assert article["meta"]["cover_image"]["url"]
    assert "citation_refs" not in str(article)
    assert article == spec.article_json


def test_actual_wechat_renderer_writes_html_and_json(tmp_path):
    spec = generated_state("social_post").content_spec
    renderer = SocialPostRenderer(wechat_renderer=WechatClawRenderer(storage_root=tmp_path))
    model = renderer.render(spec)
    assert model.title == spec.draft.meta.title
    assert model.html and model.preview_assets
    assert {file.file_type for file in model.export_files} == {"html", "json"}
    assert model.article_json == to_wechat_claw_article(spec)
