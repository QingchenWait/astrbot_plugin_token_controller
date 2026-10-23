"""Small AstrBot boundary doubles; the real plugin, Quart and persistence are tested."""
import logging
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def module(name, **attributes):
    result = ModuleType(name)
    result.__dict__.update(attributes)
    sys.modules[name] = result
    return result


def hook(**kwargs):
    return lambda method: method


module("astrbot")
module("astrbot.api", logger=logging.getLogger("astrbot-test"))
module("astrbot.api.event", AstrMessageEvent=object,
       filter=SimpleNamespace(on_waiting_llm_request=hook, on_llm_request=hook))
module("astrbot.api.provider", ProviderRequest=object)
module("astrbot.api.star", Context=object, Star=type("Star", (), {}), StarTools=None)
module("astrbot.core")
module("astrbot.core.db")
module("astrbot.core.db.po", ProviderStat=SimpleNamespace(
    token_input_other=0, token_input_cached=0, token_output=0))
module("astrbot.core.message")
module("astrbot.core.message.message_event_result", MessageChain=object)
module("astrbot.core.platform")
module("astrbot.core.platform.message_type", MessageType=SimpleNamespace(GROUP_MESSAGE="group"))
