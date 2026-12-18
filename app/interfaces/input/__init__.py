"""Input adapters: text (active) and voice (staged). All adapters normalize to
an InboundMessage so the Agent Core is modality-agnostic.
"""

from app.interfaces.input.base import InboundMessage, InputAdapter
from app.interfaces.input.text_input import TextInput
from app.interfaces.input.voice_input import VoiceInput

__all__ = ["InboundMessage", "InputAdapter", "TextInput", "VoiceInput"]
