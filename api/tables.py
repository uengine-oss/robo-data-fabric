"""Datasource table, schema, and sample browsing routes."""
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from .graph_connection import apply_neo4j_override
from mindsdb.transport import mindsdb_gateway
from registry.datasources import datasource_registry
from contracts.object_resolution import ObjectResolutionRequest, ObjectResolutionResponse
from mindsdb.object_resolution import resolve_object_context

router = APIRouter(
    prefix="/datasources", tags=["Data Sources"],
    dependencies=[Depends(apply_neo4j_override)],
)
logger = logging.getLogger(__name__)


async def _require_datasource(name: str) -> None:
    if not await datasource_registry.get_datasource(name):
        raise HTTPException(status_code=404, detail=f"DataSource '{name}' not found")

@router.get("/{name}/tables")
async def get_tables(name: str) -> dict[str, Any]:
    await _require_datasource(name)
    try:
        tables = await mindsdb_gateway.get_tables(name)
    except RuntimeError as exc:
        logger.error("Datasource table listing failed", extra={"connector_name": name})
        raise HTTPException(status_code=502, detail="테이블 목록 조회에 실패했습니다.") from exc
    return {"tables": [{"name": table} for table in tables]}


@router.get("/{name}/tables/{table}/schema")
async def get_table_schema(name: str, table: str) -> dict[str, Any]:
    await _require_datasource(name)
    try:
        columns = await mindsdb_gateway.get_table_schema(name, table)
    except RuntimeError as exc:
        logger.error(
            "Datasource schema lookup failed",
            extra={"connector_name": name, "table_name": table},
        )
        raise HTTPException(status_code=502, detail="테이블 스키마 조회에 실패했습니다.") from exc
    return {"table": table, "columns": columns}


@router.get("/{name}/tables/{table}/sample")
async def get_sample_data(name: str, table: str, limit: int = Query(10, ge=1, le=1000)) -> dict[str, Any]:
    await _require_datasource(name)
    result = await mindsdb_gateway.sample_data(name, table, limit)
    if result["type"] == "error":
        raise HTTPException(status_code=400, detail="샘플 데이터 조회에 실패했습니다.")
    return {"columns": result["columns"], "data": result["data"], "total_rows": result["row_count"]}


@router.post("/{name}/object-resolution-context", response_model=ObjectResolutionResponse)
async def resolve_datasource_objects(name: str, body: ObjectResolutionRequest) -> dict[str, Any]:
    """Resolve only referenced objects and sample only exact confirmed matches (spec 006)."""
    await _require_datasource(name)
    try:
        return await resolve_object_context(
            mindsdb_gateway,
            name,
            body.references,
            sample_limit=body.sample_limit,
            concurrency=body.concurrency,
        )
    except RuntimeError as exc:
        logger.error("Datasource object resolution failed", extra={"connector_name": name})
        raise HTTPException(status_code=502, detail="객체 메타데이터 해소에 실패했습니다.") from exc
