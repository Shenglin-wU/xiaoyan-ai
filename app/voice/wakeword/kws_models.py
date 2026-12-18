"""Which keyword-spotting model a given wake word needs — the ONE definition.

The model name was written out in kws_bridge and again in the setup script, and
`tokens_type="ppinyin"` was hardcoded in the worker. Three copies of one decision
meant the product could only ever hear a Chinese name: a user who called their
assistant FRIDAY was told the name was invalid, when what was actually missing
was the English model that upstream publishes alongside the Chinese one.

So the decision lives here, is derived from the wake word itself, and both the
installer and the runtime ask for it rather than restating it.
"""

from __future__ import annotations

from dataclasses import dataclass

_RELEASE = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/")


@dataclass(frozen=True)
class KwsModel:
    name: str
    tokens_type: str
    #: sherpa-onnx needs the BPE model file for a non-pinyin tokeniser.
    bpe_model: str = ""

    @property
    def url(self) -> str:
        return f"{_RELEASE}{self.name}.tar.bz2"


MANDARIN = KwsModel(
    name="sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01",
    tokens_type="ppinyin",
)
ENGLISH = KwsModel(
    name="sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01",
    tokens_type="bpe",
    bpe_model="bpe.model",
)

ALL = (MANDARIN, ENGLISH)


def for_wake_word(name: str) -> KwsModel:
    """The model that can hear this name.

    A name with any Chinese character needs the Mandarin model; anything else is
    read as Latin script and needs the English one. A mixed name ("小言 AI") takes
    the Mandarin model, because that is the part a user actually calls out — and
    `callable_part` is what gets tokenised, since handing "小言 AI" whole to the
    pinyin tokeniser fails on the Latin half.
    """
    from app.agent import language

    return MANDARIN if language.has_chinese(name or "") else ENGLISH


def callable_part(name: str, model: KwsModel | None = None) -> str:
    """The portion of the name the chosen model can actually tokenise.

    The whole string used to be passed straight to the tokeniser, so a mixed name
    could only ever fail: the pinyin tokeniser has no entry for "AI". Keeping the
    part that matches the model turns 「小言 AI」 into the wake word 「小言」, which
    is what someone says out loud anyway.

    Returns the name unchanged when it is already single-script, so the ordinary
    case is untouched.
    """
    import re

    from app.agent import language

    raw = (name or "").strip()
    if not raw:
        return ""
    model = model or for_wake_word(raw)
    if model.tokens_type != "ppinyin":
        # The English model's vocabulary is uppercase throughout (its own examples are
        # HEY SIRI / ALEXA), so a name typed the natural way fails to tokenise: a real
        # probe returned tokens for FRIDAY and IndexError for Friday. Casing is the
        # model's convention, not something a user should have to know.
        return raw.upper()
    if not language.has_chinese(raw):
        return raw
    kept = re.sub(r"[^㐀-䶿一-鿿]+", "", raw)
    return kept or raw


def by_name(model_name: str) -> KwsModel | None:
    for model in ALL:
        if model.name == model_name:
            return model
    return None
