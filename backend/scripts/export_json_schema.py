import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.schemas.assets import AssetResponse
from app.schemas.elements import AudioFileElement, AudioScriptElement, ChartElement, ImageElement, MindmapElement, TextElement
from app.schemas.export import ExportRequest, ExportResult
from app.schemas.outline import Outline, OutlineSection, OutlineUnit
from app.schemas.render import LectureRenderModel, PodcastRenderModel, RenderBlock, SlidePageModel, SlideRenderModel, SocialPostRenderModel
from app.schemas.request import ContentGenerationRequest, GenerationOptions
from app.schemas.specs import ElementReferenceBlock, LectureSection, LectureSpec, PodcastSpec, SlideDeckSpec, SlideSpecPage, SocialPostSpec, TextBlock
from app.schemas.task import PartialPreviewResponse, PreviewResponse, TaskEventsResponse, TaskResult, TaskUnitsResponse, UnitPreviewResponse
from app.schemas.recovery import UnitExecutionsResponse, UnitExecutionView, UnitRecoveryResponse
from app.schemas.resources import FailedResourceListResponse, ResourceRetryResponse, TaskResource
from app.schemas.state import ContentGenerationState, GenerationContext, UnitExecutionState, PublishedUnit, TaskExecution, TaskProgress, ValidationReport
from app.schemas.specs import InteractiveHtmlSectionSpec, InteractiveHtmlSpec
from app.schemas.render import InteractiveHtmlRenderModel, InteractiveHtmlRenderedUnit


SCHEMA_MODELS = [
    ContentGenerationRequest,
    GenerationOptions,
    Outline,
    OutlineSection,
    OutlineUnit,
    LectureSpec,
    LectureSection,
    SlideDeckSpec,
    SlideSpecPage,
    SocialPostSpec,
    PodcastSpec,
    TextBlock,
    ElementReferenceBlock,
    ImageElement,
    MindmapElement,
    TextElement,
    ChartElement,
    AudioScriptElement,
    AudioFileElement,
    LectureRenderModel,
    RenderBlock,
    SlidePageModel,
    SlideRenderModel,
    SocialPostRenderModel,
    PodcastRenderModel,
    AssetResponse,
    ExportRequest,
    ExportResult,
    PreviewResponse,
    PartialPreviewResponse,
    TaskEventsResponse,
    TaskUnitsResponse,
    UnitPreviewResponse,
    TaskResult,
    ContentGenerationState,
    GenerationContext,
    UnitExecutionState,
    PublishedUnit,
    TaskExecution,
    TaskProgress,
    ValidationReport,
    UnitExecutionView,
    UnitExecutionsResponse,
    UnitRecoveryResponse,
    TaskResource,
    FailedResourceListResponse,
    ResourceRetryResponse,
    InteractiveHtmlSectionSpec,
    InteractiveHtmlSpec,
    InteractiveHtmlRenderedUnit,
    InteractiveHtmlRenderModel,
]


def main() -> None:
    output_dir = BACKEND_DIR / "schema_exports"
    output_dir.mkdir(exist_ok=True)
    for model in SCHEMA_MODELS:
        path = output_dir / f"{model.__name__}.schema.json"
        path.write_text(
            json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
