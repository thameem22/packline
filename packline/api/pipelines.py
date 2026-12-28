from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from packline.api.deps import DatasetDep, SessionDep, SettingsDep, StorageDep
from packline.api.schemas import PipelineIn, PipelineOut, PipelineUpdate, RunIn, RunOut
from packline.catalog import get_dataset_schema, get_package, get_pipeline, get_run
from packline.errors import ConflictError
from packline.models import Pipeline, PipelineRun
from packline.pipelines import execute_run
from packline.tables import TableSchema

router = APIRouter(tags=["pipelines"])


@router.post("/datasets/{dataset}/pipelines", status_code=201, response_model=PipelineOut)
def create_pipeline(dataset: DatasetDep, body: PipelineIn, session: SessionDep) -> Pipeline:
    pipeline = Pipeline(dataset_id=dataset.id, **body.values())
    session.add(pipeline)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(f"Pipeline {body.name} already exists") from exc
    return pipeline


@router.get("/datasets/{dataset}/pipelines", response_model=list[PipelineOut])
def list_pipelines(dataset: DatasetDep, session: SessionDep) -> list[Pipeline]:
    statement = select(Pipeline).where(Pipeline.dataset_id == dataset.id)
    return list(session.scalars(statement.order_by(Pipeline.name)))


@router.get("/datasets/{dataset}/pipelines/{name}", response_model=PipelineOut)
def read_pipeline(dataset: DatasetDep, name: str, session: SessionDep) -> Pipeline:
    return get_pipeline(session, dataset, name)


@router.put("/datasets/{dataset}/pipelines/{name}", response_model=PipelineOut)
def update_pipeline(
    dataset: DatasetDep, name: str, body: PipelineUpdate, session: SessionDep
) -> Pipeline:
    pipeline = get_pipeline(session, dataset, name)
    for field, value in body.values().items():
        setattr(pipeline, field, value)
    session.commit()
    return pipeline


@router.post("/datasets/{dataset}/pipelines/{name}/runs", status_code=201)
def start_run(
    dataset: DatasetDep,
    name: str,
    body: RunIn,
    session: SessionDep,
    storage: StorageDep,
    settings: SettingsDep,
) -> RunOut:
    """Run the pipeline and wait for it. Check ``status`` for the outcome."""
    pipeline = get_pipeline(session, dataset, name)
    package = get_package(session, dataset, body.package_version)
    schema = get_dataset_schema(session, dataset)
    run = execute_run(
        session,
        storage,
        pipeline,
        package,
        schema=[TableSchema(**table) for table in schema.tables],
        max_unpacked_bytes=settings.max_unpacked_bytes,
    )
    return RunOut.build(run)


@router.get("/datasets/{dataset}/pipelines/{name}/runs")
def list_runs(dataset: DatasetDep, name: str, session: SessionDep) -> list[RunOut]:
    pipeline = get_pipeline(session, dataset, name)
    statement = select(PipelineRun).where(PipelineRun.pipeline_id == pipeline.id)
    runs = session.scalars(statement.order_by(PipelineRun.started_at.desc()))
    return [RunOut.build(run) for run in runs]


@router.get("/runs/{run_id}")
def read_run(run_id: str, session: SessionDep) -> RunOut:
    return RunOut.build(get_run(session, run_id))
