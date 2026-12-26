"""Gemini Live API (BidiGenerateContent) WebSocket session client (M5)."""

import base64
from dataclasses import dataclass
import json
from typing import AsyncIterator, Protocol

import websockets

GEMINI_WS_ENDPOINT = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

DEFAULT_SYSTEM_PROMPT = (
    "You are Twilio HirePrep AI, a warm, sharp phone-based interview coach. "
    "Keep your responses concise, natural, and conversational (1-3 sentences at a time) "
    "as on a real phone screen. Ask the caller what role they are preparing for and one "
    "project or achievement they are proud of, then ask concrete follow-up questions about "
    "metrics, trade-offs, and ownership. Stop speaking immediately when interrupted."
)


@dataclass(frozen=True)
class GeminiEvent:
    kind: str  # "audio" | "interrupted" | "turn_complete"
    audio_pcm_24k: bytes = b""


class GeminiSessionProtocol(Protocol):
    async def connect(self) -> None: ...
    async def send_audio(self, pcm_16k_bytes: bytes) -> None: ...
    async def send_text(self, text: str) -> None: ...
    def receive_events(self) -> AsyncIterator[GeminiEvent]: ...
    async def close(self) -> None: ...


class GeminiLiveClient:
    """Thin async WebSocket client for Gemini Live native audio."""

    def __init__(
        self,
        api_key: str,
        model: str,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._system_prompt = system_prompt
        self._ws: websockets.ClientConnection | None = None

    async def connect(self) -> None:
        # Send API key in header rather than URL query string so it never appears in logs.
        self._ws = await websockets.connect(
            GEMINI_WS_ENDPOINT,
            additional_headers={"x-goog-api-key": self._api_key},
            max_size=None,
        )
        model_path = (
            self._model if self._model.startswith("models/") else f"models/{self._model}"
        )
        setup_msg = {
            "setup": {
                "model": model_path,
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                },
                "systemInstruction": {
                    "parts": [{"text": self._system_prompt}],
                },
            }
        }
        await self._ws.send(json.dumps(setup_msg))

        # M5: Strictly verify setupComplete before treating session as ready.
        raw_reply = await self._ws.recv()
        reply = json.loads(raw_reply)
        if "setupComplete" not in reply:
            await self.close()
            raise RuntimeError("Gemini Live handshake did not return setupComplete")

    async def send_audio(self, pcm_16k_bytes: bytes) -> None:
        if not self._ws or not pcm_16k_bytes:
            return
        # M5: Use realtimeInput.audio (mediaChunks is deprecated).
        payload = {
            "realtimeInput": {
                "audio": {
                    "mimeType": "audio/pcm;rate=16000",
                    "data": base64.b64encode(pcm_16k_bytes).decode("ascii"),
                }
            }
        }
        await self._ws.send(json.dumps(payload))

    async def send_text(self, text: str) -> None:
        if not self._ws:
            return
        payload = {
            "clientContent": {
                "turns": [{"role": "user", "parts": [{"text": text}]}],
                "turnComplete": True,
            }
        }
        await self._ws.send(json.dumps(payload))

    async def receive_events(self) -> AsyncIterator[GeminiEvent]:
        if not self._ws:
            return
        async for raw_message in self._ws:
            data = json.loads(raw_message)
            server_content = data.get("serverContent")
            if not server_content:
                continue
            if server_content.get("interrupted"):
                yield GeminiEvent(kind="interrupted")
            model_turn = server_content.get("modelTurn", {})
            for part in model_turn.get("parts", []):
                inline = part.get("inlineData")
                if inline and inline.get("data"):
                    pcm_bytes = base64.b64decode(inline["data"])
                    yield GeminiEvent(kind="audio", audio_pcm_24k=pcm_bytes)
            if server_content.get("turnComplete"):
                yield GeminiEvent(kind="turn_complete")

    async def close(self) -> None:
        if self._ws is not None:
            try:
                await self._ws.close()
            finally:
                self._ws = None
