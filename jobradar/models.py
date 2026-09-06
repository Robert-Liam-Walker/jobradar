import hashlib
from dataclasses import dataclass, field, asdict


@dataclass
class Job:
    source: str            # greenhouse | lever | ashby | workday | hn | remotive | remoteok
    company: str
    title: str
    url: str
    location: str = ""
    remote: bool | None = None
    posted_at: str = ""    # ISO-8601 date if known
    description: str = ""  # plain text
    salary: str = ""
    employment_type: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        return hashlib.sha1(f"{self.source}|{self.url}".encode()).hexdigest()[:16]

    def to_row(self) -> dict:
        d = asdict(self)
        d["id"] = self.id
        d["remote"] = None if self.remote is None else int(self.remote)
        d.pop("extra", None)
        return d
