from app.generators.unit_specs.lecture_policy import build_lecture_image_spec
from app.schemas.outline import OutlineUnit
from app.schemas.specs import ElementReferenceBlock, LectureSection, RequiredElementSpec, TextBlock
from app.schemas.state import UnitGenerationInput


def build_lecture_unit_spec_fallback(
    state: UnitGenerationInput, unit: OutlineUnit, chunk_ids: list[str]
) -> LectureSection:
    section_id = f"lecture_{unit.id}"
    options = state.context.normalized_request or {}

    required_elements: list[RequiredElementSpec] = []
    blocks = [
        TextBlock(
            id=f"{section_id}_intro",
            title=f"{unit.title}: core idea",
            content=(
                f"{unit.core_message}\n\n"
                f"This section helps learners reach the goal: {unit.goal}. Start from the core idea, then connect each "
                "detail back to the larger learning path."
            ),
            citations=chunk_ids,
        )
    ]

    image_spec = build_lecture_image_spec(
        unit=unit,
        unit_spec_id=section_id,
        request_id=state.request_id,
        chunk_ids=chunk_ids,
        style=str(options["image_style"]) if options.get("image_style") else None,
    )
    required_elements.append(image_spec)
    blocks.append(
        ElementReferenceBlock(
            id=f"{section_id}_image_ref",
            title=image_spec.title,
            element_id=image_spec.element_id,
        )
    )

    points = unit.key_points or ["core concept", "key relationship", "application scenario"]
    blocks.append(
        TextBlock(
            id=f"{section_id}_details",
            title=f"{unit.title}: detailed explanation",
            content="\n\n".join(
                f"{index}. {point}: explain what this means, why it matters, and how it connects to '{unit.title}'."
                for index, point in enumerate(points, 1)
            ),
            citations=chunk_ids,
        )
    )

    blocks.append(
        TextBlock(
            id=f"{section_id}_summary",
            title=f"{unit.title}: wrap-up",
            content=(
                f"After this section, learners should be able to restate '{unit.core_message}' in their own words and "
                "use the listed points as a compact review framework."
            ),
            citations=chunk_ids,
        )
    )

    return LectureSection(
        id=section_id,
        outline_unit_id=unit.id,
        order=unit.order,
        title=unit.title,
        summary=unit.core_message,
        learning_goal=unit.goal,
        source_chunk_ids=chunk_ids,
        required_elements=required_elements,
        blocks=blocks,
    )
