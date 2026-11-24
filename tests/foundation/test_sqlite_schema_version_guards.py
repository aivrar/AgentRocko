from __future__ import annotations

import sqlite3

import pytest

from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.harness_event_store import HarnessEventStore, HarnessEventStoreError
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentError
from agent_rocko.observability import ObservabilityAuthority, ObservabilityError
from agent_rocko.private_worker_lifecycle import (
    PrivateWorkerError,
    PrivateWorkerLifecycleAuthority,
)
from agent_rocko.product_artifacts import ProductArtifactError, ProductArtifactStore
from agent_rocko.vme_application_services import VmeApplicationAuthority
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore


_FUTURE_SCHEMA_VERSION = 1_000_000


def _future_database(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(f"PRAGMA user_version={_FUTURE_SCHEMA_VERSION}")


def _assert_future_version_preserved(path) -> None:
    with sqlite3.connect(path) as connection:
        assert (
            connection.execute("PRAGMA user_version").fetchone()[0]
            == _FUTURE_SCHEMA_VERSION
        )


@pytest.mark.parametrize(
    "relative_path,factory,error_type",
    (
        (
            "harness.sqlite3",
            lambda path, _tmp_path: HarnessEventStore(path),
            HarnessEventStoreError,
        ),
        (
            "jobs.sqlite3",
            lambda path, _tmp_path: DurableJobDocumentStore(path),
            JobDocumentError,
        ),
        (
            "artifacts/artifact-manifests.sqlite3",
            lambda path, _tmp_path: ProductArtifactStore(path.parent),
            ProductArtifactError,
        ),
        (
            "observability.sqlite3",
            lambda path, _tmp_path: ObservabilityAuthority(path),
            ObservabilityError,
        ),
    ),
)
def test_core_stores_reject_future_schema_without_downgrade(
    tmp_path, relative_path, factory, error_type
):
    path = tmp_path / relative_path
    _future_database(path)

    with pytest.raises(error_type, match="schema"):
        factory(path, tmp_path)

    _assert_future_version_preserved(path)


def test_private_worker_store_rejects_future_schema_without_downgrade(tmp_path):
    path = tmp_path / "private-workers.sqlite3"
    _future_database(path)
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="schema-guard-test",
    )

    with pytest.raises(PrivateWorkerError, match="schema"):
        PrivateWorkerLifecycleAuthority(
            path,
            containment=containment,
            build_id="build-test",
            instance_id="schema-guard-test",
        )

    _assert_future_version_preserved(path)


def test_vme_store_rejects_future_schema_without_downgrade(tmp_path):
    path = tmp_path / "vme-application.sqlite3"
    _future_database(path)
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")

    with pytest.raises(ValueError, match="schema"):
        VmeApplicationAuthority(projects, artifacts, path)

    _assert_future_version_preserved(path)
