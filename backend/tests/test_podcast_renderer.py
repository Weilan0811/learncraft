import json
from pathlib import Path

from app.schemas.elements import AudioFileElement
from app.services.audio_assembler_service import AudioAssemblerService
from app.services.storage_service import LocalStorageService
from app.validators.podcast_validator import PodcastValidator
from tests.generated_examples import generated_state


def test_actual_podcast_output_preserves_segment_order_and_voice_mapping():
    state = generated_state("podcast_script")
    model = state.render_model
    assert PodcastValidator().validate_final_render(model).ok
    assert [segment.order for segment in model.segments] == sorted(segment.order for segment in model.segments)
    assert [asset.order for asset in model.audio_assets] == [segment.order for segment in model.segments]
    assert all(segment.voice == ("Ethan" if segment.speaker == "Person1" else "Cherry") for segment in model.segments)
    assert all("<Person" not in segment.text for segment in model.segments)
    assert model.final_audio_url and model.audio_manifest_url


def test_actual_speech_files_assemble_without_tts_replacement(tmp_path):
    storage = LocalStorageService(storage_root=tmp_path)
    speech = (Path(__file__).parent / "fixtures/podcast_speech.wav").read_bytes()
    assets = []
    for order in [1, 2]:
        record = storage.save_bytes(f"speech_{order}", "speech.wav", speech, "audio/wav", "audio")
        assets.append(AudioFileElement(id=record.asset_id, title="语音", speaker="Person1", voice="Ethan",
                                      audio_url=record.url, format="wav", order=order))
    record = AudioAssemblerService(output_format="wav").assemble(asset_id="combined", title="语音合成", audio_assets=assets, storage_service=storage)
    assert record.metadata["duration_seconds"] > 1.9
    assert storage.read_bytes(record.asset_id).startswith(b"RIFF")
