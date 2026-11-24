"""Unknown request cost stays unknown; historical production evidence is immutable."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.learning_trajectory import LearningTrajectory, LearningTrajectoryConflict
from agent_rocko.production_learning import ProductionLearningTrajectoryRecorder
from .test_model_harness_runtime import _runtime, _session


def arguments():
    digest=lambda text: hashlib.sha256(text.encode()).hexdigest()
    return dict(service_id="service",build_id="build",instance_id="instance",session_id="session",
        request_id="same-request",phase="chat",provider_id="provider",requested_model="model",
        policy_id="policy",policy_sha256=digest("policy"),role_id="worker",selected_skill_ids=(),
        prompt_sha256=digest("prompt"),routing_receipt_sha256=digest("routing"),
        response_sha256=digest("response"),started_at_ns=1,completed_at_ns=1000001,
        latency_us=1000,cpu_time_us=None,peak_rss_bytes=None,provider_tokens=3)


@pytest.mark.parametrize("cpu,rss",[(None,None),(25.5,1073741824)])
def test_runtime_does_not_attribute_missing_or_process_scoped_measurements_to_one_turn(
        tmp_path,monkeypatch,cpu,rss):
    runtime,worker,_=_runtime(tmp_path,["finished"])
    recorder=ProductionLearningTrajectoryRecorder(tmp_path/"learning.sqlite3")
    runtime.learning_recorder=recorder
    original=worker.execute
    def execute(*args,**kwargs):
        return replace(original(*args,**kwargs),process_cpu_ms=cpu,process_peak_rss_bytes=rss)
    monkeypatch.setattr(worker,"execute",execute)
    result=runtime.chat(_session(),request_id="measured-chat",prompt="read only test")
    assert result.result.process_cpu_ms==cpu and result.result.process_peak_rss_bytes==rss
    recorded=recorder.store.load(recorder.store.list_ids(split="production")[0])
    assert recorded.schema_version==2 and recorded.steps[0].schema_version==2
    assert recorded.steps[0].cpu_time_us is None and recorded.steps[0].peak_rss_bytes is None
    schema=json.loads((Path(__file__).resolve().parents[2]/"contracts/product/learning-trajectory.schema.json").read_text())
    Draft202012Validator(schema).validate(recorded.as_dict())


def test_v1_production_replay_preserves_bytes_but_rejects_changed_evidence(tmp_path):
    template=ProductionLearningTrajectoryRecorder(tmp_path/"template.sqlite3")
    new,_=template.record_completed_turn(**arguments())
    legacy=new.as_dict()
    legacy["schema_version"]=1
    legacy["steps"][0].update(schema_version=1,cpu_time_us=123,peak_rss_bytes=4096)
    old=LearningTrajectory.from_dict(legacy)
    recorder=ProductionLearningTrajectoryRecorder(tmp_path/"legacy.sqlite3")
    recorder.store.record(old)
    def raw_record():
        with sqlite3.connect(recorder.store.database_path) as connection:
            return connection.execute("SELECT record_sha256,record_json FROM learning_trajectories").fetchone()
    before=raw_record()
    actual,replayed=recorder.record_completed_turn(**arguments())
    assert replayed and actual==old and raw_record()==before
    assert recorder.store.count()==1
    changed=dict(arguments(),response_sha256=hashlib.sha256(b"changed response").hexdigest())
    with pytest.raises(LearningTrajectoryConflict):
        recorder.record_completed_turn(**changed)
    assert raw_record()==before
    schema=json.loads((Path(__file__).resolve().parents[2]/"contracts/product/learning-trajectory.schema.json").read_text())
    validator=Draft202012Validator(schema)
    validator.validate(legacy)
    invalid=json.loads(json.dumps(legacy)); invalid["steps"][0]["cpu_time_us"]=None
    assert list(validator.iter_errors(invalid))
    with pytest.raises(ValueError):
        LearningTrajectory.from_dict(invalid)


def test_v2_normal_replay_and_legacy_validation_remain_strict(tmp_path):
    recorder=ProductionLearningTrajectoryRecorder(tmp_path/"new.sqlite3")
    first,replayed=recorder.record_completed_turn(**arguments())
    assert not replayed
    assert recorder.record_completed_turn(**arguments())==(first,True)
    invalid=first.as_dict(); invalid["schema_version"]=1
    with pytest.raises(ValueError,match="version 1"):
        LearningTrajectory.from_dict(invalid)
