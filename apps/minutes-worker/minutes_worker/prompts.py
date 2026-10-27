"""Model message contract shared by the minutes pipeline."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Message:
    role: str
    content: str
