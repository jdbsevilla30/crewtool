"""Provider-neutral contracts for discovery, readback and guarded changes.

Adapters must evaluate preconditions at the provider when applying a change;
a prior read alone cannot prevent concurrent updates.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Generic, Mapping, Protocol, TypeVar


class Outcome(Enum):
    FOUND = "found"
    ABSENT = "absent"
    FORBIDDEN = "forbidden"
    UNSUPPORTED = "unsupported"
    INCONCLUSIVE = "inconclusive"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class Identity:
    provider: str
    scope: str
    kind: str
    key: str


@dataclass(frozen=True)
class Record:
    identity: Identity
    revision: str
    fields: Mapping[str, str]


T = TypeVar("T")


@dataclass(frozen=True)
class Result(Generic[T]):
    outcome: Outcome
    value: T | None = None

    def __post_init__(self):
        if (self.outcome is Outcome.FOUND) != (self.value is not None):
            raise ValueError("FOUND requires a value; other outcomes cannot carry one")


@dataclass(frozen=True)
class Listing:
    provider: str
    scope: str
    kind: str
    records: tuple[Record, ...]
    complete: bool

    def __post_init__(self):
        if any((r.identity.provider, r.identity.scope, r.identity.kind) !=
               (self.provider, self.scope, self.kind) for r in self.records):
            raise ValueError("listing records must match its coverage")

    def find(self, identity: Identity) -> Result[Record]:
        if (identity.provider, identity.scope, identity.kind) != (self.provider, self.scope, self.kind):
            return Result(Outcome.INCONCLUSIVE)
        for record in self.records:
            if record.identity == identity:
                return Result(Outcome.FOUND, record)
        return Result(Outcome.ABSENT if self.complete else Outcome.INCONCLUSIVE)


@dataclass(frozen=True)
class Precondition:
    identity: Identity
    revision: str


class Tracker(Protocol):
    def list_projects(self, scope: str) -> Result[Listing]: ...
    def read(self, identity: Identity) -> Result[Record]: ...
    def create_project(self, scope: str, name: str) -> Result[Record]: ...
    def create_team(self, scope: str, name: str) -> Result[Record]: ...
    def create_workspace(self, name: str) -> Result[Record]: ...
    def update(self, precondition: Precondition, fields: Mapping[str, str]) -> Result[Record]: ...


class SourceControl(Protocol):
    def list_repositories(self, scope: str) -> Result[Listing]: ...
    def read(self, identity: Identity) -> Result[Record]: ...
    def create_repository(self, scope: str, name: str) -> Result[Record]: ...
    def update(self, precondition: Precondition, fields: Mapping[str, str]) -> Result[Record]: ...
