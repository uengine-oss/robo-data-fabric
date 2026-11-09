"""Reference-scoped exact object resolution over the existing MindsDB gateway."""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Any, Protocol

from contracts.object_resolution import ObjectReferenceRequest


class ObjectMetadataGateway(Protocol):
    async def get_tables(self, database: str) -> list[str]: ...
    async def get_table_schema(self, database: str, table: str) -> list[dict[str, Any]]: ...
    async def sample_data(self, database: str, table: str, limit: int) -> dict[str, Any]: ...


async def resolve_object_context(
    gateway: ObjectMetadataGateway,
    datasource: str,
    references: list[ObjectReferenceRequest],
    *,
    sample_limit: int,
    concurrency: int,
) -> dict[str, Any]:
    """Resolve exact local objects; never confirm database-link or fuzzy candidates."""
    started = time.monotonic()
    table_names = await gateway.get_tables(datasource)
    provider_calls = 1
    candidates: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for physical_name in table_names:
        schema, name = _split_physical_name(physical_name)
        candidates[name.upper()].append((schema, physical_name))

    sem = asyncio.Semaphore(max(1, concurrency))
    unresolved_by_key: dict[str, dict[str, Any]] = {}
    matched_by_key: dict[str, tuple[ObjectReferenceRequest, dict[str, Any], str, str]] = {}
    for reference in references:
        base = {
            "key": reference.key,
            "datasource": datasource,
            "schema_name": reference.schema_name,
            "object_name": reference.object_name,
            "physical_name": "",
            "columns": [],
            "sample_rows": [],
        }
        if reference.database_link:
            unresolved_by_key[reference.key] = {
                **base, "status": "unresolved", "reason": "database_link_metadata_unavailable",
            }
            continue
        if reference.case_sensitive_identifiers:
            # The generic provider surface does not expose identifier quoting metadata.
            # Case-folding a quoted object/column can bind a different physical identity,
            # so preserve it as unresolved until the provider can prove exact semantics.
            unresolved_by_key[reference.key] = {
                **base, "status": "unresolved",
                "reason": "case_sensitive_identifier_metadata_unavailable",
            }
            continue
        matches = list(candidates.get(reference.object_name.upper(), ()))
        if reference.schema_name:
            matches = [
                item for item in matches
                if item[0] and item[0].upper() == reference.schema_name.upper()
            ]
        if not matches:
            unresolved_by_key[reference.key] = {
                **base, "status": "unresolved", "reason": "exact_object_not_found",
            }
            continue
        if len(matches) != 1:
            unresolved_by_key[reference.key] = {
                **base, "status": "unresolved", "reason": "ambiguous_exact_name",
            }
            continue
        schema, physical_name = matches[0]
        matched_by_key[reference.key] = (reference, base, schema, physical_name)

    physical_names = list(dict.fromkeys(
        physical_name for _, _, _, physical_name in matched_by_key.values()
    ))

    async def fetch_schema(physical_name: str) -> tuple[str, list[dict[str, Any]] | None]:
        nonlocal provider_calls
        async with sem:
            provider_calls += 1
            try:
                columns = await gateway.get_table_schema(datasource, physical_name)
            except RuntimeError:
                return physical_name, None
            return physical_name, columns

    schemas = dict(await asyncio.gather(*(fetch_schema(name) for name in physical_names)))
    valid_physical_names: list[str] = []
    for reference, _, _, physical_name in matched_by_key.values():
        columns = schemas[physical_name]
        if columns is None:
            continue
        available = {
            str(column.get("name") or "").upper()
            for column in columns if column.get("name")
        }
        requested = {name.upper() for name in reference.qualified_columns if name}
        if requested <= available and physical_name not in valid_physical_names:
            valid_physical_names.append(physical_name)

    async def fetch_sample(physical_name: str) -> tuple[str, list[dict[str, Any]], bool]:
        nonlocal provider_calls
        async with sem:
            provider_calls += 1
            try:
                sample = await gateway.sample_data(datasource, physical_name, sample_limit)
            except RuntimeError:
                return physical_name, [], True
        if sample.get("type") != "table":
            return physical_name, [], True
        names = [str(name) for name in sample.get("columns") or ()]
        rows: list[dict[str, Any]] = []
        for row in sample.get("data") or ():
            if isinstance(row, (list, tuple)) and len(row) == len(names):
                rows.append(dict(zip(names, row)))
        return physical_name, rows, False

    samples: dict[str, tuple[list[dict[str, Any]], bool]] = {}
    if sample_limit:
        sample_results = await asyncio.gather(*(
            fetch_sample(name) for name in valid_physical_names
        ))
        samples = {
            physical_name: (rows, unavailable)
            for physical_name, rows, unavailable in sample_results
        }

    results: list[dict[str, Any]] = []
    for reference in references:
        if reference.key in unresolved_by_key:
            results.append(unresolved_by_key[reference.key])
            continue
        _, base, schema, physical_name = matched_by_key[reference.key]
        columns = schemas[physical_name]
        if columns is None:
            results.append({
                **base, "physical_name": physical_name,
                "status": "unresolved", "reason": "schema_lookup_failed",
            })
            continue
        available = {
            str(column.get("name") or "").upper()
            for column in columns if column.get("name")
        }
        requested = {name.upper() for name in reference.qualified_columns if name}
        if not requested <= available:
            results.append({
                **base, "schema_name": schema or reference.schema_name,
                "physical_name": physical_name, "columns": columns,
                "status": "unresolved", "reason": "qualified_column_not_found",
            })
            continue
        sample_rows, sample_unavailable = samples.get(physical_name, ([], False))
        results.append({
            **base, "schema_name": schema or reference.schema_name,
            "physical_name": physical_name, "columns": columns,
            "sample_rows": sample_rows,
            "status": "confirmed",
            "reason": (
                "exact_metadata_match_sample_unavailable"
                if sample_unavailable else "exact_metadata_match"
            ),
        })
    return {
        "datasource": datasource,
        "results": results,
        "metrics": {
            "distinct_references": len(references),
            "provider_calls": provider_calls,
            "confirmed": sum(item["status"] == "confirmed" for item in results),
            "unresolved": sum(item["status"] == "unresolved" for item in results),
            "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
        },
    }


def _split_physical_name(value: str) -> tuple[str, str]:
    clean = str(value).strip()
    if "." not in clean:
        return "", clean
    return tuple(clean.rsplit(".", 1))  # type: ignore[return-value]
