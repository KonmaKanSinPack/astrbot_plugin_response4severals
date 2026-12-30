"""Exercise the real message collector with only AstrBot framework boundaries stubbed."""
import asyncio
import importlib
from pathlib import Path
import sys
import types


for name in (
    "astrbot", "astrbot.api", "astrbot.api.event", "astrbot.api.star",
    "astrbot.api.message_components", "astrbot.core", "astrbot.core.utils",
    "astrbot.core.utils.session_waiter", "astrbot.core.agent",
    "astrbot.core.agent.message", "astrbot.core.conversation_mgr",
):
    module = types.ModuleType(name)
    module.__path__ = []
    sys.modules[name] = module
    if "." in name:
        parent, child = name.rsplit(".", 1)
        setattr(sys.modules[parent], child, module)


class Logger:
    def __init__(self):
        self.errors = []

    def info(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        self.errors.append(args)

    def error(self, *args, **kwargs):
        self.errors.append(args)


class Star:
    def __init__(self, context=None):
        self.context = context


class Config(dict):
    pass


class Segment:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class MessageChain:
    def message(self, text):
        self.text = text
        return self


def passthrough(*args, **kwargs):
    return lambda function: function


class Controller:
    def __init__(self):
        self.keeps = []

    def keep(self, **kwargs):
        self.keeps.append(kwargs)


pending = []
controllers = []
waiter_calls = []


def session_waiter(**options):
    def decorate(function):
        async def wait(initial_event):
            waiter_calls.append(options)
            controller = Controller()
            controllers.append(controller)
            for event in pending:
                await function(controller, event)
            raise TimeoutError
        return wait
    return decorate


api = sys.modules["astrbot.api"]
api.logger = Logger()
api.AstrBotConfig = Config
events = sys.modules["astrbot.api.event"]
events.filter = types.SimpleNamespace(
    event_message_type=passthrough,
    EventMessageType=types.SimpleNamespace(PRIVATE_MESSAGE="private"),
)
events.AstrMessageEvent = Segment
events.MessageEventResult = Segment
events.MessageChain = MessageChain
stars = sys.modules["astrbot.api.star"]
stars.Star = Star
stars.Context = type("Context", (), {})
stars.register = passthrough
waiters = sys.modules["astrbot.core.utils.session_waiter"]
waiters.session_waiter = session_waiter
waiters.SessionController = Controller
for name in ("AssistantMessageSegment", "UserMessageSegment", "TextPart"):
    setattr(sys.modules["astrbot.core.agent.message"], name, Segment)
sys.modules["astrbot.core.conversation_mgr"].Conversation = Segment
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
main = importlib.import_module("main")


class Event:
    def __init__(self, raw, text="hello"):
        self.message_obj = types.SimpleNamespace(raw_message=raw)
        self.message_str = text
        self.unified_msg_origin = "private:123"
        self.stopped = 0

    def stop_event(self):
        self.stopped += 1

    def plain_result(self, text):
        return text


class Conversations:
    async def get_curr_conversation_id(self, uid):
        return "conversation"

    async def get_conversation(self, uid, cid):
        return None

    async def add_message_pair(self, **kwargs):
        self.pair = kwargs


class Context:
    def __init__(self):
        self.conversation_manager = Conversations()
        self.provider_manager = types.SimpleNamespace(selected_default_persona=None)
        self.prompts = []
        self.sent = []

    async def get_current_chat_provider_id(self, uid):
        return "provider"

    def get_using_provider(self):
        return self

    async def text_chat(self, **kwargs):
        self.prompts.append(kwargs["prompt"])
        return types.SimpleNamespace(completion_text="answer")

    async def send_message(self, uid, chain):
        self.sent.append((uid, chain.text))


def setup_plugin(followups=()):
    pending[:] = followups
    controllers.clear()
    waiter_calls.clear()
    api.logger.errors.clear()
    context = Context()
    return main.Chat4severals_Plugin(context, Config(timer=4)), context


async def collect(plugin, event):
    results = [result async for result in plugin.on_all_message(event)]
    assert results == [], "The collector must not yield its exception/error response"


def test_tuple_outer_message_completes_normal_text_collection():
    plugin, context = setup_plugin()
    event = Event(("adapter", "payload"))
    asyncio.run(collect(plugin, event))
    assert context.prompts == ["hello"]
    assert context.sent == [(event.unified_msg_origin, "answer")]
    assert len(waiter_calls) == 1
    assert plugin._session_states == {}
    assert event.stopped > 0
    assert api.logger.errors == []


def test_waiter_tuple_collects_text_and_input_status_only_renews():
    typing = Event({"sub_type": "input_status"}, "MUST_NOT_COLLECT")
    ordinary = Event(("adapter", "payload"), "second")
    plugin, context = setup_plugin([typing, ordinary])
    asyncio.run(collect(plugin, Event({"sub_type": "normal"}, "first")))
    assert context.prompts == ["firstsecond\n"]
    assert "MUST_NOT_COLLECT" not in context.prompts[0]
    assert controllers[0].keeps == [
        {"timeout": 4, "reset_timeout": True},
        {"timeout": 4, "reset_timeout": True},
    ]
    assert plugin._session_states == {}
    assert api.logger.errors == []


def test_dict_behavior_and_other_non_dict_messages():
    plugin, context = setup_plugin()
    asyncio.run(collect(plugin, Event({"sub_type": "input_status"})))
    assert plugin._session_states == {}
    assert waiter_calls == []
    assert context.prompts == []
    for raw in ({"sub_type": "normal"}, {}, "raw text", None):
        plugin, context = setup_plugin()
        asyncio.run(collect(plugin, Event(raw, "normal text")))
        assert context.prompts == ["normal text"]
        assert len(waiter_calls) == 1
        assert plugin._session_states == {}
        assert api.logger.errors == []
