from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from hermeshq.services import chat_media
from hermeshq.services.toolsets_pedido import seleccion_progresiva_detallada


class TestHermesChat:
    def test_whisper_starts_from_cache_without_network(self, monkeypatch):
        from unittest.mock import Mock

        from hermeshq.services import voice

        load = Mock()
        monkeypatch.setattr("faster_whisper.WhisperModel", load)
        monkeypatch.setattr(voice, "_WHISPER_MODEL", None)
        monkeypatch.setattr(voice, "_WHISPER_MODEL_NAME", None)
        assert voice._load_whisper("base") is load.return_value
        assert voice._load_whisper("base") is load.return_value
        load.assert_called_once_with("base", device="cpu", compute_type="int8", local_files_only=True)

    async def test_extracts_verified_input_only_and_limits_context(self, tmp_path):
        uploads = tmp_path / "uploads"
        uploads.mkdir()
        entries = []
        for name in ("stock.csv", "counts.txt", "items.json"):
            path = uploads / name
            path.write_text(name + " 90862" + "x" * 26000)
            entries.append({"path": f"uploads/{name}", "media_type": "text/plain"})
        md = {"attachments": entries}
        context = chat_media.attachment_context
        assert not await context(None, None, md, tmp_path, ["file"], [])
        md["web_media_verified"] = True
        result = await context(None, None, md, tmp_path, ["file"], [])
        files = json.loads(result.splitlines()[-1])
        assert len(files) == 3
        assert all("90862" in item["excerpt"] and item["cut"] for item in files)
        assert sum(len(item["excerpt"]) for item in files) <= 16000
        restricted = await context(None, None, md, tmp_path, ["file"], ["file"])
        assert "90862" not in restricted
        (uploads / "stock.csv").unlink()
        with pytest.raises(ValueError):
            await context(None, None, md, tmp_path, ["file"], [])

    async def test_no_active_content_preview(self, tmp_path):
        for ext in ("html", "svg", "zip"):
            path = tmp_path / f"content.{ext}"
            path.write_text("<script>example()</script>")
            assert not await chat_media.preview(path)
            assert not await chat_media.preview(path, True)

    async def test_audio_without_tool_and_failed_transcription(self, tmp_path, monkeypatch):
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def factory():
            yield None

        (tmp_path / "uploads").mkdir()
        (tmp_path / "uploads" / "voice.webm").write_bytes(b"test-data")
        md = {"web_media_verified": True, "attachments": [{"path": "uploads/voice.webm", "media_type": "audio/webm"}]}
        config = {"stt_enabled": "true", "stt_language": "en", "stt_model": "base"}
        monkeypatch.setattr(chat_media, "agent_voice_engine", AsyncMock(return_value=("voice-local", config)))
        speech = AsyncMock(side_effect=RuntimeError("unavailable"))
        monkeypatch.setattr(chat_media, "transcribe", speech)
        await chat_media.attachment_context(factory, None, md, tmp_path, ["hermeshq_audio"], ["hermeshq_audio"])
        speech.assert_not_called()
        context = await chat_media.attachment_context(factory, None, md, tmp_path, ["hermeshq_audio"], [])
        speech.assert_awaited_once_with(b"test-data", language="en", model_name="base")
        assert "Transcription failed" in context

    def test_tools_selected_from_file_types_without_granting_permissions(self):
        task = SimpleNamespace(
            prompt="Please review",
            metadata_json={
                "web_media_verified": True,
                "attachments": [
                    {"path": "uploads/a.png", "media_type": "image/png"},
                    {"path": "uploads/b.webm", "media_type": "audio/webm"},
                    {"path": "uploads/c.xlsx", "media_type": "application/octet-stream"},
                ],
            },
        )
        enabled = ["hermeshq_audio", "vision", "hermeshq_documentos"]
        granted, selected, specific = seleccion_progresiva_detallada(task, enabled)
        assert granted == enabled
        assert set(selected) == {"hermeshq_audio", "vision"}
        assert specific == ["hq_leer_documento"]
        assert seleccion_progresiva_detallada(task, ["file"]) == (["file"], [], [])
