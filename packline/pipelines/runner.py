"""Run a pipeline: load a package, apply the steps, adapt to the schema, check, publish."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from packline.catalog import publish_version
from packline.db import utc_now
from packline.errors import PacklineError
from packline.models import Package, Pipeline, PipelineRun, RunStage
from packline.packages import PackageArchive
from packline.pipelines.adapt import adapt_tables
from packline.pipelines.definition import load_steps
from packline.pipelines.steps import apply_step
from packline.storage import Storage
from packline.tables import TableData, TableSchema, check_integrity
from packline.tables.data import count_rows

logger = logging.getLogger(__name__)

Tables = dict[str, TableData]


class _StageLog:
    """Times each stage and records its outcome."""

    def __init__(self, run_id: str, names: list[str]) -> None:
        self.run_id = run_id
        self.names = names
        self.stages: list[RunStage] = []

    def run(self, tables: Tables | None, action: Callable[[], Tables]) -> Tables:
        stage = RunStage(
            run_id=self.run_id,
            position=len(self.stages) + 1,
            name=self.names[len(self.stages)],
            status="running",
            rows_in=None if tables is None else count_rows(tables),
        )
        self.stages.append(stage)
        started = time.perf_counter()
        try:
            result = action()
        except Exception as exc:
            stage.status = "failed"
            stage.error = _describe(exc)
            raise
        finally:
            stage.duration_ms = round((time.perf_counter() - started) * 1000)
        stage.status = "succeeded"
        stage.rows_out = count_rows(result)
        return result

    def finished(self) -> list[RunStage]:
        """All stages, with the ones that never started marked as skipped."""
        done = len(self.stages)
        skipped = [
            RunStage(run_id=self.run_id, position=position, name=name, status="skipped")
            for position, name in enumerate(self.names[done:], start=done + 1)
        ]
        return self.stages + skipped


def execute_run(
    session: Session,
    storage: Storage,
    pipeline: Pipeline,
    package: Package,
    *,
    schema: list[TableSchema],
    max_unpacked_bytes: int,
) -> PipelineRun:
    """Run a pipeline to completion.

    A failing run is returned with status ``failed`` rather than raised. The new
    base view version and the successful run are committed together, so a failure
    at any point leaves the previous version as the latest one.
    """
    run = PipelineRun(
        pipeline_id=pipeline.id,
        package_id=package.id,
        target_view=pipeline.target_view,
        steps=pipeline.steps,
        status="running",
    )
    session.add(run)
    session.commit()
    run_id = run.id
    dataset_id = pipeline.dataset_id

    steps = load_steps(run.steps)
    step_names = [step.type for step in steps]
    log = _StageLog(
        run_id, ["load_package", *step_names, "adapt_schema", "check_integrity", "publish"]
    )
    version_id: str | None = None

    def load() -> Tables:
        content = storage.package_path(package.id).read_bytes()
        return PackageArchive.open(content, max_unpacked_bytes=max_unpacked_bytes).read_tables()

    def adapt() -> Tables:
        adapted, notes = adapt_tables(tables, schema)
        log.stages[-1].notes = notes
        return adapted

    def check() -> Tables:
        check_integrity(tables)
        return tables

    def publish() -> Tables:
        nonlocal version_id
        version = publish_version(
            session,
            storage,
            dataset_id=dataset_id,
            view_name=run.target_view,
            run_id=run_id,
            tables=tables,
        )
        version_id = version.id
        return tables

    try:
        tables = log.run(None, load)
        for step in steps:
            current = tables
            tables = log.run(current, lambda s=step, t=current: apply_step(s, t))
        tables = log.run(tables, adapt)
        tables = log.run(tables, check)
        log.run(tables, publish)
        run.status = "succeeded"
        run.finished_at = utc_now()
        session.add_all(log.finished())
        session.commit()
    except Exception as exc:
        if not isinstance(exc, PacklineError):
            logger.exception("run %s failed unexpectedly", run_id)
        session.rollback()
        if version_id is not None:
            storage.view_path(version_id).unlink(missing_ok=True)
        run = session.get_one(PipelineRun, run_id)
        run.status = "failed"
        run.error = _describe(exc)
        run.finished_at = utc_now()
        session.add_all(log.finished())
        session.commit()
    session.refresh(run)
    return run


def _describe(exc: Exception) -> str:
    if isinstance(exc, PacklineError):
        return str(exc)
    return "Internal error; see the server log"
