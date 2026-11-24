import pytest

from agent_rocko import model_hub
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
from agent_rocko.model_hub_application_services import build_model_hub_application_service_bindings


def test_hub_info_resolves_branch_and_rejects_wrong_exact_commit(tmp_path, monkeypatch):
    observed = []
    revision = "a" * 40
    def remote(url):
        observed.append(url)
        return {"sha": revision, "siblings": [{"rfilename": "model.ninfer", "size": 123}]}
    monkeypatch.setattr(model_hub, "_read_json", remote)
    manager = model_hub.ModelHubDownloadManager(tmp_path / "hub")
    context = ApplicationServiceContext("browse-revision", ApplicationPrincipal.internal("user", ("models:manage",)))
    try:
        read = build_model_hub_application_service_bindings(manager)[0].handler
        result = read(context, {"action": "info", "repository_id": "test/model", "revision": "quant/SC_3.00"})
        assert result["revision"] == revision and result["files"][0]["filename"] == "model.ninfer"
        assert observed == ["https://huggingface.co/api/models/test/model/revision/quant%2FSC_3.00?blobs=true"]
        with pytest.raises(ApplicationServiceError, match="different commit"):
            read(context, {"action": "info", "repository_id": "test/model", "revision": "b" * 40})
        for bad in ("../main", "quant/../main", " ", "x" * 129):
            count = len(observed)
            with pytest.raises(ApplicationServiceError):
                read(context, {"action": "info", "repository_id": "test/model", "revision": bad})
            assert len(observed) == count
    finally:
        manager.shutdown()
