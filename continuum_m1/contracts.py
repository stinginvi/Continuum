"""按能力分离的应用契约。领域和用例无需识别具体客户端。"""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Agent:
    key: str
    title: str
    capabilities: frozenset[str]


class Registry:
    def __init__(self, *profiles):
        self.entries = {p.key:p for p in profiles}
        if len(self.entries)!=len(profiles):
            raise ValueError("适配器编号重复。")

    def supporting(self, capability):
        return tuple(p for p in self.entries.values() if capability in p.capabilities)


class ProjectAdapter(Protocol):
    profile: Agent
    def inspect(self, root, connection): ...
    def install(self, plan): ...
    def verify(self, manifest): ...
    def contains(self,manifest,cwd): ...
    def remove(self, manifest): ...


@dataclass(frozen=True)
class Event:
    kind: str
    session: str
    cwd: str
    turn: str = ""
    prompt: str = ""


class EventAdapter(Protocol):
    def decode(self, data: dict) -> Event: ...


class DeliveryAdapter(Protocol):
    def encode(self, summary: str) -> dict: ...


@dataclass(frozen=True)
class DeliveryItem:
    number: int
    text: str
    primary: str
    dependencies: tuple
    direct: bool = False


@dataclass(frozen=True)
class Outcome:
    reason: str
    text: str = ""
    ids: tuple = ()
    items: tuple[DeliveryItem,...] = ()

@dataclass(frozen=True)
class Stream:
    path: str
    thread: str
    directory: str
    archived: bool
    offset: int
    size: int
    identity: str


@dataclass(frozen=True)
class Turn:
    key: str
    started: float
    ended: float
    directory: str
    messages: tuple = ()
    state: str = "complete"
    rollback: int = 0
    unknown: int = 0
    dropped: int = 0


@dataclass(frozen=True)
class Step:
    checkpoint: dict
    turn: Turn | None = None
    gap: str = ""
    pending: str = ""


class SourceAdapter(Protocol):
    profile: Agent
    def discover(self, home): ...
    def changes(self, directories, known): ...
    def initial(self, stream): ...
    def baseline(self, stream): ...
    def advance(self, stream, checkpoint, since, allowed) -> Step: ...
    def unchanged(self, stream, checkpoint) -> bool: ...
    def current_input(self, stream, checkpoint, turn_id, prompt) -> bool: ...
