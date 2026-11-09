from __future__ import annotations

import asyncio
import unittest

from contracts.object_resolution import ObjectReferenceRequest
from mindsdb.object_resolution import resolve_object_context


class FakeGateway:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def get_tables(self, database: str) -> list[str]:
        self.calls.append(("tables", database))
        return ["RWIS.RDIB2EN_TB", "RWIS.RDD01DD_TB", "OTHER.RDD01DD_TB"]

    async def get_table_schema(self, database: str, table: str):
        self.calls.append(("schema", database, table))
        columns = {
            "RWIS.RDIB2EN_TB": [
                {"name": "BNB_CODE", "type": "VARCHAR"},
                {"name": "SUB_TAGSN", "type": "NUMBER"},
            ],
            "RWIS.RDD01DD_TB": [
                {"name": "VAL", "type": "NUMBER"},
                {"name": "TAGSN", "type": "NUMBER"},
            ],
        }
        return columns[table]

    async def sample_data(self, database: str, table: str, limit: int):
        self.calls.append(("sample", database, table, limit))
        return {"type": "table", "columns": ["ID"], "data": [[1]], "row_count": 1}


def _run_exact_schema_and_columns_confirm_without_cross_table_ownership() -> None:
    asyncio.run(_exact_schema_and_columns())


async def _exact_schema_and_columns() -> None:
    gateway = FakeGateway()
    result = await resolve_object_context(
        gateway, "water", [
            ObjectReferenceRequest(
                key="A", raw_reference="RWIS.RDIB2EN_TB", schema_name="RWIS",
                object_name="RDIB2EN_TB", qualified_columns=["BNB_CODE", "SUB_TAGSN"],
            ),
            ObjectReferenceRequest(
                key="B", raw_reference="RWIS.RDD01DD_TB", schema_name="RWIS",
                object_name="RDD01DD_TB", qualified_columns=["VAL", "TAGSN"],
            ),
        ], sample_limit=1, concurrency=2,
    )

    assert [item["status"] for item in result["results"]] == ["confirmed", "confirmed"]
    assert [column["name"] for column in result["results"][0]["columns"]] == ["BNB_CODE", "SUB_TAGSN"]
    assert [column["name"] for column in result["results"][1]["columns"]] == ["VAL", "TAGSN"]
    assert result["metrics"]["provider_calls"] == 5
    assert gateway.calls.count(("tables", "water")) == 1


def _run_ambiguous_linked_and_column_mismatch_stay_unresolved_without_samples() -> None:
    asyncio.run(_unresolved_cases())


async def _unresolved_cases() -> None:
    gateway = FakeGateway()
    result = await resolve_object_context(
        gateway, "water", [
            ObjectReferenceRequest(key="amb", raw_reference="RDD01DD_TB", object_name="RDD01DD_TB"),
            ObjectReferenceRequest(
                key="remote", raw_reference="RDD01DD_TB@RWIS", object_name="RDD01DD_TB",
                database_link="RWIS",
            ),
            ObjectReferenceRequest(
                key="badcol", raw_reference="RWIS.RDIB2EN_TB", schema_name="RWIS",
                object_name="RDIB2EN_TB", qualified_columns=["VAL"],
            ),
            ObjectReferenceRequest(
                key="quoted", raw_reference='"Rwis"."Orders"', schema_name='"Rwis"',
                object_name='"Orders"', case_sensitive_identifiers=True,
            ),
        ], sample_limit=5, concurrency=2,
    )

    assert [item["reason"] for item in result["results"]] == [
        "ambiguous_exact_name", "database_link_metadata_unavailable", "qualified_column_not_found",
        "case_sensitive_identifier_metadata_unavailable",
    ]
    assert not [call for call in gateway.calls if call[0] == "sample"]


def _run_sample_failure_does_not_revoke_confirmed_metadata() -> None:
    class SampleFailGateway(FakeGateway):
        async def sample_data(self, database: str, table: str, limit: int):
            self.calls.append(("sample", database, table, limit))
            raise RuntimeError("controlled")

    async def run() -> None:
        result = await resolve_object_context(
            SampleFailGateway(), "water", [ObjectReferenceRequest(
                key="A", raw_reference="RWIS.RDIB2EN_TB", schema_name="RWIS",
                object_name="RDIB2EN_TB", qualified_columns=["BNB_CODE"],
            )], sample_limit=5, concurrency=1,
        )
        assert result["results"][0]["status"] == "confirmed"
        assert result["results"][0]["reason"] == "exact_metadata_match_sample_unavailable"
        assert result["results"][0]["sample_rows"] == []

    asyncio.run(run())


def _run_repeated_physical_identity_fetches_schema_and_sample_once() -> None:
    async def run() -> None:
        gateway = FakeGateway()
        result = await resolve_object_context(
            gateway, "water", [
                ObjectReferenceRequest(
                    key="A1", raw_reference="RWIS.RDIB2EN_TB", schema_name="RWIS",
                    object_name="RDIB2EN_TB", qualified_columns=["BNB_CODE"],
                ),
                ObjectReferenceRequest(
                    key="A2", raw_reference="RWIS.RDIB2EN_TB", schema_name="RWIS",
                    object_name="RDIB2EN_TB", qualified_columns=["SUB_TAGSN"],
                ),
            ], sample_limit=5, concurrency=2,
        )

        assert [item["status"] for item in result["results"]] == ["confirmed", "confirmed"]
        assert result["metrics"]["provider_calls"] == 3
        assert gateway.calls.count(("schema", "water", "RWIS.RDIB2EN_TB")) == 1
        assert gateway.calls.count(("sample", "water", "RWIS.RDIB2EN_TB", 5)) == 1

    asyncio.run(run())


class ObjectResolutionTest(unittest.TestCase):
    def test_exact_schema_and_columns_confirm_without_cross_table_ownership(self) -> None:
        _run_exact_schema_and_columns_confirm_without_cross_table_ownership()

    def test_ambiguous_linked_and_column_mismatch_stay_unresolved_without_samples(self) -> None:
        _run_ambiguous_linked_and_column_mismatch_stay_unresolved_without_samples()

    def test_sample_failure_does_not_revoke_confirmed_metadata(self) -> None:
        _run_sample_failure_does_not_revoke_confirmed_metadata()

    def test_repeated_physical_identity_fetches_schema_and_sample_once(self) -> None:
        _run_repeated_physical_identity_fetches_schema_and_sample_once()


if __name__ == "__main__":
    unittest.main()
