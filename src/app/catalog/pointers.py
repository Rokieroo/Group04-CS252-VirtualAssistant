"""Exercise pointers: where a source's own exercises are, never the exercises (#227).

A source whose license keeps only a link and a location (ADR 004 section 6), or whose
terms forbid feeding it to a model (OpenStax), can still send a learner to the right
exercises. A pointer keeps the link, the section, which exercises, the license and
``no_ai_ingest``. It has no field for a prompt, choice or answer, and nothing fetches
or prompts with its page: the daily link check asks for the status alone (HEAD).

Pointers are entered by hand: reviewed in ``data/catalog/exercise_pointers.yaml`` or
added on the admin catalog page. Both go through :class:`Pointer`.
"""

import json
from pathlib import Path
from typing import Annotated
from uuid import NAMESPACE_URL, uuid5

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.catalog.sources import load_sources
from app.catalog.taxonomy import subjects

PATH = Path(__file__).resolve().parents[3] / "data/catalog/exercise_pointers.yaml"

# Short on purpose: a location such as "exercises 3-7" fits, a pasted question does not.
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class Pointer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str  # an id of data/policy/catalog_sources.yaml
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
    section: Label  # e.g. "chapter 2" or "section 2.4"
    exercises: Label  # e.g. "the Review Questions" or "exercises 3-7"
    license: str
    no_ai_ingest: bool = True
    subjects: list[str] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def _allowed(self):
        provider = load_sources().providers.get(self.provider)
        if provider is None or provider.use != "source":
            raise ValueError("unknown_provider")
        if self.license not in provider.licenses:
            raise ValueError("license_not_allowed_for_provider")
        if not self.url.startswith("https://") or not provider.owns(self.url):
            raise ValueError("url_not_on_provider_domain")
        if not set(self.subjects) <= {row["id"] for row in subjects()}:
            raise ValueError("unknown_subject")
        if len(set(self.subjects)) != len(self.subjects):
            raise ValueError("duplicate_subject")
        return self

    @property
    def id(self) -> str:
        """Stable, so loading the same pointer twice updates it in place. JSON keeps
        the parts apart: no section or exercises text can run into the next."""
        return str(uuid5(NAMESPACE_URL, json.dumps([self.url, self.section, self.exercises])))


def load_pointers(path: Path = PATH) -> list[Pointer]:
    return [Pointer(**row) for row in yaml.safe_load(path.read_text(encoding="utf-8"))["pointers"]]
