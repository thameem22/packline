from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from packline.catalog import get_dataset
from packline.config import Settings
from packline.models import Dataset
from packline.storage import Storage


def _session(request: Request) -> Iterator[Session]:
    with request.app.state.database.session() as session:
        yield session


def _storage(request: Request) -> Storage:
    return request.app.state.storage


def _settings(request: Request) -> Settings:
    return request.app.state.settings


SessionDep = Annotated[Session, Depends(_session)]
StorageDep = Annotated[Storage, Depends(_storage)]
SettingsDep = Annotated[Settings, Depends(_settings)]


def _dataset(dataset: str, session: SessionDep) -> Dataset:
    return get_dataset(session, dataset)


DatasetDep = Annotated[Dataset, Depends(_dataset)]
