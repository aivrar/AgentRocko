"""Owner-checked ASR receipt import; recovery never uploads or loads a worker."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Mapping

from .application_services import ApplicationServiceError, _clone_json
from .job_document_store import JobDocumentConflict
from .log_failure_note import note_failure
from .tts_private_api import TtsPrivateApiError


MAX_RESULT_BYTES = 2 * 1024 * 1024
_GENERATION = re.compile(r"[0-9a-f]{32}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _json(value, maximum=MAX_RESULT_BYTES):
    try:
        raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise TtsPrivateApiError("ASR receipt contains invalid finite JSON", status=502, ambiguous=True) from exc
    if not 0 < len(raw) <= maximum:
        raise TtsPrivateApiError("ASR receipt exceeds its byte limit", status=502, ambiguous=True)
    return raw


def _sha(value):
    return hashlib.sha256(_json(value, 4096)).hexdigest()


def _conflict(message):
    return ApplicationServiceError("tts.transcription_identity_conflict", message, status=409)


class TranscriptionOperations:
    def __init__(self, authority, artifacts, client_factory, lifetime_factory, sanitize):
        self.authority, self.artifacts = authority, artifacts
        self.client_factory, self.lifetime_factory, self.sanitize = client_factory, lifetime_factory, sanitize

    def _reserve(self, context, payload, action, identity=None):
        return self.authority.reserve(operation_id=payload["operation_id"],
            owner_id=context.principal.principal_id, idempotency_key=payload["idempotency_key"],
            capability_id="tts.transcribe", action=action, request=payload, model="whisper",
            transcription_identity=identity)

    def _replay(self, snapshot, attempt=None):
        if snapshot.document["state"] == "completed" and isinstance(snapshot.document.get("result"), Mapping):
            result = dict(snapshot.document["result"])
            # Completion history is immutable; current artifact integrity is not.
            # Replays verify locally, with no private call, ACK or new inference.
            if attempt is not None:
                if (snapshot.document["action"] == "recover_result"
                        and set(result) == {"target_operation_id", "recovery"}):
                    recovery = result["recovery"]
                    if (result["target_operation_id"] != attempt["binding"]["operation_id"]
                            or not isinstance(recovery, Mapping)
                            or set(recovery) != {"status", "private_state", "new_inference"}
                            or recovery["new_inference"] is not False
                            or not isinstance(recovery["private_state"], str)
                            or not isinstance(recovery["status"], str)
                            or recovery["private_state"] not in {"accepted", "dispatched", "unknown", "completed", "failed", "unavailable"}
                            or recovery["status"] not in {"known_rejected", "unresolved"}
                            or (recovery["status"] == "known_rejected" and recovery["private_state"] != "failed")):
                        raise _conflict("The saved no-transcript recovery result is invalid")
                else:
                    self._verify_saved_result(attempt, result)
            return result
        if snapshot.document["state"] == "rejected":
            raise ApplicationServiceError("tts.prior_request_rejected", "The exact prior TTS request was rejected", status=409)
        raise ApplicationServiceError("tts.indeterminate_prior_attempt",
            "The prior TTS attempt is not safe to submit automatically; observe it or recover its retained result", status=409)

    def _client(self, context, lifetime, attempt=None, maximum=30):
        client = self.client_factory(context, timeout_seconds=min(maximum, lifetime.remaining_seconds(submitted=False)))
        if attempt is not None:
            client.headers = {**client.headers, "X-AR-ASR-Namespace": attempt["binding"]["authority_namespace"]}
        return client

    def _namespace(self, owner):
        store = self.authority.store
        key = "tts-transcription-namespace"
        try:
            record = store.load(key)
        except KeyError:
            try:
                record = store.create(key, {"schema_version": 1, "namespace": uuid.uuid4().hex},
                    document_schema="creator.tts.transcription.namespace", document_schema_version=1,
                    command_id="tts-transcription-namespace:create")
            except JobDocumentConflict:
                record = store.load(key)
        namespace = record.document.get("namespace")
        if (record.document_schema != "creator.tts.transcription.namespace"
                or not isinstance(namespace, str) or not _GENERATION.fullmatch(namespace)):
            raise _conflict("The transcription authority namespace is invalid")
        return hashlib.sha256((namespace + "\0" + owner).encode()).hexdigest()

    def _bind(self, snapshot, identity, protocol):
        if (type(protocol.get("protocol_version")) is not int or protocol["protocol_version"] != 1
                or not isinstance(protocol.get("gateway_generation"), str)
                or not _GENERATION.fullmatch(protocol["gateway_generation"])
                or type(protocol.get("max_input_bytes")) is not int
                or protocol["max_input_bytes"] < identity["size_bytes"]
                or type(protocol.get("max_result_bytes")) is not int
                or not 0 < protocol["max_result_bytes"] <= MAX_RESULT_BYTES):
            raise TtsPrivateApiError("ASR retained-result protocol is incompatible", status=502)
        generation = protocol["gateway_generation"]
        binding = {name: identity[name] for name in identity if name != "schema_version"}
        binding.update(authority_namespace=self._namespace(snapshot.document["owner_id"]),
                       operation_id=snapshot.document["operation_id"])
        attempt = dict(protocol_version=1, submission_id=f"asr-{generation}-{uuid.uuid4().hex}",
                       origin_generation=generation, binding=binding)
        document = {**snapshot.document, "private_transcription_attempt": attempt}
        updated = self.authority.store.save(snapshot.document_id, document, expected_revision=snapshot.revision,
            command_id=f'{snapshot.document["operation_id"]}:private-transcription:{snapshot.revision + 1}')
        return updated, attempt

    @staticmethod
    def _attempt(snapshot):
        if snapshot.document.get("capability_id") != "tts.transcribe" or snapshot.document.get("action") != "transcribe":
            raise _conflict("The target is not an original transcription attempt")
        attempt = snapshot.document.get("private_transcription_attempt")
        if attempt is None:
            return None
        identity = snapshot.document.get("transcription_identity")
        if (not isinstance(attempt, dict) or set(attempt) != {"protocol_version", "submission_id", "origin_generation", "binding"}
                or type(attempt["protocol_version"]) is not int or attempt["protocol_version"] != 1
                or not isinstance(attempt["origin_generation"], str)
                or not _GENERATION.fullmatch(attempt["origin_generation"])
                or not isinstance(attempt["submission_id"], str)
                or not re.fullmatch(r"asr-" + attempt["origin_generation"] + r"-[0-9a-f]{32}", attempt["submission_id"])
                or not isinstance(identity, dict) or identity.get("schema_version") != 1
                or not isinstance(attempt["binding"], dict)):
            raise _conflict("The saved private transcription binding is invalid")
        expected = {name: identity[name] for name in identity if name != "schema_version"}
        expected.update(operation_id=snapshot.document["operation_id"],
                        authority_namespace=attempt["binding"].get("authority_namespace"))
        namespace = expected["authority_namespace"]
        if (not isinstance(namespace, str) or not _DIGEST.fullmatch(namespace)
                or attempt["binding"] != expected
                or identity.get("semantic_sha256") != _sha({name: value for name, value in identity.items()
                                                            if name != "semantic_sha256"})):
            raise _conflict("The saved private transcription input identity changed")
        return attempt

    @staticmethod
    def _receipt(value, attempt):
        fields = {"protocol_version", "submission_id", "origin_generation", "binding", "state",
                  "worker_identity_sha256", "reason_code", "result_sha256", "result_size_bytes", "result_retained"}
        if (not isinstance(value, Mapping) or set(value) not in (fields, fields | {"result"})
                or type(value.get("protocol_version")) is not int or value["protocol_version"] != 1
                or value.get("submission_id") != attempt["submission_id"]
                or value.get("origin_generation") != attempt["origin_generation"]
                or _json(value.get("binding"), 4096) != _json(attempt["binding"], 4096)
                or not isinstance(value.get("state"), str)
                or value["state"] not in {"accepted", "dispatched", "unknown", "completed", "failed"}
                or type(value.get("result_retained")) is not bool
                or type(value.get("result_size_bytes")) is not int):
            raise TtsPrivateApiError("ASR receipt does not match the original attempt", status=502, ambiguous=True)
        if value["state"] == "completed":
            if (not isinstance(value.get("worker_identity_sha256"), str)
                    or not _DIGEST.fullmatch(value["worker_identity_sha256"])
                    or not isinstance(value.get("result_sha256"), str)
                    or not _DIGEST.fullmatch(value["result_sha256"])
                    or not 0 < value["result_size_bytes"] <= MAX_RESULT_BYTES):
                raise TtsPrivateApiError("ASR completed receipt is invalid", status=502, ambiguous=True)
            if value["result_retained"]:
                if not isinstance(value.get("result"), Mapping) or "_agent_rocko_operation_id" in value["result"]:
                    raise TtsPrivateApiError("ASR retained result is invalid", status=502, ambiguous=True)
                raw = _json(value["result"])
                if hashlib.sha256(raw).hexdigest() != value["result_sha256"] or len(raw) != value["result_size_bytes"]:
                    raise TtsPrivateApiError("ASR retained result hash or size changed", status=502, ambiguous=True)
            elif "result" in value:
                raise TtsPrivateApiError("ASR receipt falsely labels its result as unavailable", status=502, ambiguous=True)
        elif "result" in value or value["result_retained"] or value["result_size_bytes"] != 0 or value["result_sha256"] is not None:
            raise TtsPrivateApiError("Unsettled ASR receipt contains a terminal result", status=502, ambiguous=True)
        return dict(value)

    def _settle(self, snapshot, state, *, result=None, failure_code=None):
        # A late original caller cannot overwrite canonical recovery. CAS races
        # converge only for this exact owner/request/private-attempt identity.
        for _ in range(3):
            current = self.authority.require_owned(snapshot.document["operation_id"], snapshot.document["owner_id"])
            for field in ("request_sha256", "capability_id", "action", "transcription_identity", "private_transcription_attempt"):
                if current.document.get(field) != snapshot.document.get(field):
                    raise _conflict("The transcription changed during settlement")
            if current.document["state"] == "completed":
                if state == "completed" and (
                    current.document["result"].get("transcript_artifact", {}).get("artifact_id")
                    != result.get("transcript_artifact", {}).get("artifact_id")
                ):
                    raise _conflict("Two transcription completions disagree")
                return current
            if (state == "rejected" and current.document["state"] == "rejected"
                    and failure_code is not None and current.document["failure_code"] == failure_code):
                return current
            if current.document["state"] not in {"reserved", "indeterminate"}:
                raise _conflict("The transcription is already settled differently")
            try:
                return self.authority.transition(current, state, result=result, failure_code=failure_code)
            except JobDocumentConflict:
                continue
        raise _conflict("Concurrent transcription settlement is busy; inspect its saved result")

    def _persist(self, context, upstream, identity, operation_id, lifetime, receipt=None, recovered=False):
        if not isinstance(upstream, Mapping) or "_agent_rocko_operation_id" in upstream:
            raise TtsPrivateApiError("Transcription response has reserved operation metadata", status=502, ambiguous=True)
        manifest = self.artifacts.verify(identity["input_artifact_id"])
        if manifest.sha256 != identity["input_sha256"] or manifest.size_bytes != identity["size_bytes"] or manifest.media_type != identity["media_type"]:
            raise _conflict("The original transcription audio changed")
        lifetime.remaining_seconds(submitted=True)
        raw = _json({**upstream, "_agent_rocko_operation_id": operation_id},
                    MAX_RESULT_BYTES + 4096 if receipt else 64 * 1024 * 1024 + 4096)
        settings = identity["settings"]
        transcript = self.artifacts.put_bytes(raw, media_type="application/json",
            producer="agent-rocko.tts.transcription", operation_id=operation_id, job_id="tts:" + operation_id,
            parent_artifact_ids=(manifest.artifact_id,), provenance={"whisper_size": settings["size"], "task": settings["task"]},
            metadata={"word_timestamps": settings["word_timestamps"]})
        sanitized, redactions = self.sanitize(upstream)
        public = transcript.as_dict()
        public.pop("relative_path", None)
        lifetime.remaining_seconds(submitted=True)
        result = dict(transcript_artifact=public, transcription=sanitized, private_fields_redacted=redactions,
                      technical_validation={"valid": True, "json_persisted": True})
        if receipt is not None:
            result["retained_result"] = dict(protocol_version=1, sha256=receipt["result_sha256"],
                size_bytes=receipt["result_size_bytes"], recovered_after_response_loss=recovered)
        return result

    def _verify_saved_result(self, attempt, result):
        # A saved pointer is not proof that the imported blob still exists.
        # This guard precedes reusing a completed/raced result and every ACK.
        try:
            binding = attempt["binding"]
            public = result["transcript_artifact"]
            manifest = self.artifacts.verify(public["artifact_id"])
            operation_id = binding["operation_id"]
            if (manifest.media_type != "application/json"
                    or manifest.producer != "agent-rocko.tts.transcription"
                    or manifest.operation_id != operation_id or manifest.job_id != "tts:" + operation_id
                    or manifest.parent_artifact_ids != (binding["input_artifact_id"],)
                    or not 0 < manifest.size_bytes <= MAX_RESULT_BYTES + 4096
                    or any(public.get(key) != getattr(manifest, key)
                           for key in ("sha256", "size_bytes", "media_type", "producer", "operation_id", "job_id"))):
                raise ValueError("saved transcript manifest/lineage differs")
            source = self.artifacts.verify(binding["input_artifact_id"])
            if (source.sha256 != binding["input_sha256"] or source.size_bytes != binding["size_bytes"]
                    or source.media_type != binding["media_type"]):
                raise ValueError("original audio identity differs")
            raw = b"".join(self.artifacts.iter_verified_range(manifest))
            if len(raw) != manifest.size_bytes or hashlib.sha256(raw).hexdigest() != manifest.sha256:
                raise ValueError("saved transcript bytes differ")
            wrapped = json.loads(raw)
            if (not isinstance(wrapped, dict) or wrapped.pop("_agent_rocko_operation_id", None) != operation_id):
                raise ValueError("saved transcript operation wrapper differs")
            canonical = _json(wrapped)
            retained = result["retained_result"]
            if (type(retained.get("protocol_version")) is not int or retained["protocol_version"] != 1
                    or hashlib.sha256(canonical).hexdigest() != retained.get("sha256")
                    or len(canonical) != retained.get("size_bytes")
                    or manifest.provenance.get("whisper_size") != binding["settings"]["size"]
                    or manifest.provenance.get("task") != binding["settings"]["task"]
                    or manifest.metadata.get("word_timestamps") != binding["settings"]["word_timestamps"]):
                raise ValueError("saved canonical transcription/settings differ")
            sanitized, redactions = self.sanitize(wrapped)
            if (not isinstance(result.get("transcription"), Mapping)
                    or _json(_clone_json(result["transcription"])) != _json(sanitized)
                    or type(result.get("private_fields_redacted")) is not int
                    or result["private_fields_redacted"] != redactions):
                raise ValueError("saved public transcription/redactions differ")
        except Exception as exc:
            raise _conflict("The saved transcript failed verification. This check did not acknowledge a retained ASR backup or rerun inference.") from exc

    def _acknowledge(self, context, lifetime, attempt, result):
        self._verify_saved_result(attempt, result)
        try:
            self._client(context, lifetime, attempt).request_json("POST",
                f'/api/transcribe/attempts/{attempt["submission_id"]}/acknowledge',
                payload={"result_sha256": result["retained_result"]["sha256"],
                         "artifact_id": result["transcript_artifact"]["artifact_id"]}, maximum=4096)
        except (TtsPrivateApiError, ApplicationServiceError) as error:
            note_failure("speech.transcript_retention_release_failed",
                         "The transcript was saved, but the speech worker was not told to release its retained copy.",
                         component="tts_transcription_operations", error=error,
                         code="speech.transcript_release_failed",
                         correlation={"operation_id": attempt["binding"]["operation_id"]})
            # A verified durable app result must remain successful when cleanup
            # is unavailable or its remaining deadline is exhausted.
            pass

    def transcribe(self, context, payload, identity, filename):
        snapshot, fresh = self._reserve(context, payload, "transcribe", identity)
        if not fresh:
            return self._replay(snapshot, self._attempt(snapshot))
        submitted, attempt = False, None
        try:
            lifetime = self.lifetime_factory(context)
            try:
                protocol = self._client(context, lifetime, maximum=5).request_json(
                    "GET", "/api/transcribe/attempts/protocol", maximum=4096)
            except TtsPrivateApiError as exc:
                if exc.status != 404:
                    raise
                protocol = None  # Explicit legacy compatibility, not a recovery fallback.
            lifetime.remaining_seconds(submitted=False)
            fields = {name: str(value).lower() if type(value) is bool else value
                      for name, value in identity["settings"].items()}
            if protocol is not None:
                snapshot, attempt = self._bind(snapshot, identity, protocol)
                fields.update(submission_id=attempt["submission_id"], binding_json=_json(attempt["binding"], 4096).decode())
            lifetime.remaining_seconds(submitted=False)
            submitted = True
            remaining = lifetime.remaining_seconds(submitted=False)
            upload_budget = max(0.05, remaining - min(30.0, remaining * 0.1))
            upstream = self._client(context, lifetime, maximum=upload_budget).upload_audio_artifact(
                "/api/transcribe/upload", fields=fields, filename=filename, media_type=identity["media_type"],
                size_bytes=identity["size_bytes"], chunks=self.artifacts.iter_range(identity["input_artifact_id"]), lifetime=lifetime)
            receipt = self._receipt(upstream, attempt) if attempt is not None else None
            if receipt is not None:
                if (receipt["state"] == "failed" and receipt["reason_code"] == "asr.worker_deferred"
                        and isinstance(receipt["worker_identity_sha256"], str)
                        and _DIGEST.fullmatch(receipt["worker_identity_sha256"])):
                    raise TtsPrivateApiError("Speech resource wait ended before transcription; retry when capacity is available", status=409)
                if receipt["state"] != "completed" or not receipt["result_retained"]:
                    raise TtsPrivateApiError("The original ASR attempt has no retained completion yet", status=409, ambiguous=True)
                upstream = receipt["result"]
            result = self._persist(context, upstream, identity, payload["operation_id"], lifetime, receipt)
            settled = self._settle(snapshot, "completed", result=result)
        except Exception as exc:
            ambiguous = submitted and (not isinstance(exc, TtsPrivateApiError) or exc.ambiguous
                                       or exc.status is None or 200 <= exc.status < 300
                                       or exc.status >= 500)
            self._settle(snapshot, "indeterminate" if ambiguous else "rejected",
                failure_code="tts.private_outcome_unknown" if ambiguous else "tts.private_rejected")
            raise
        result = dict(settled.document["result"])
        if attempt is not None:
            self._acknowledge(context, lifetime, attempt, result)
        return result

    def _observe(self, context, snapshot, lifetime, *, include_result):
        attempt = self._attempt(snapshot)
        if attempt is None:
            return None, None
        path = f'/api/transcribe/attempts/{attempt["submission_id"]}?include_result=' + str(include_result).lower()
        try:
            value = self._client(context, lifetime, attempt).request_json("GET", path,
                maximum=MAX_RESULT_BYTES + 8192 if include_result else 8192)
        except TtsPrivateApiError as exc:
            lifetime.remaining_seconds(submitted=False)
            if exc.status in (404, 405):
                return attempt, None
            raise
        lifetime.remaining_seconds(submitted=False)
        return attempt, self._receipt(value, attempt) if include_result else self._receipt_summary(value, attempt)

    def _receipt_summary(self, value, attempt):
        # Observation deliberately requests no result bytes; retain the same
        # identity/terminal checks without pretending those bytes were verified.
        if isinstance(value, Mapping) and value.get("state") == "completed" and value.get("result_retained"):
            summary = dict(value)
            summary["result_retained"] = False
            checked = self._receipt(summary, attempt)
            checked["result_retained"] = True
            return checked
        return self._receipt(value, attempt)

    def status(self, context, operation_id):
        snapshot = self.authority.require_owned(operation_id, context.principal.principal_id)
        attempt = self._attempt(snapshot)
        lifetime = self.lifetime_factory(context)
        _, receipt = self._observe(context, snapshot, lifetime, include_result=False) if attempt else (None, None)
        return dict(operation_id=operation_id, state=snapshot.document["state"],
            private_state=receipt["state"] if receipt else "unavailable",
            original_attempt_correlated=attempt is not None,
            canonical_recovery_supported=attempt is not None and receipt is not None,
            result_retained=receipt["result_retained"] if receipt else False,
            new_inference=False)

    def _fence_unadmitted(self, context, lifetime, attempt):
        # An unavailable receipt alone proves nothing. Only the current origin
        # can atomically fence an absent token against a delayed upload.
        try:
            protocol = self._client(context, lifetime, maximum=5).request_json(
                "GET", "/api/transcribe/attempts/protocol", maximum=4096)
        except TtsPrivateApiError as exc:
            lifetime.remaining_seconds(submitted=False)
            if exc.status in (404, 405):
                return None
            raise
        lifetime.remaining_seconds(submitted=False)
        if (not isinstance(protocol, Mapping) or type(protocol.get("protocol_version")) is not int
                or protocol["protocol_version"] != 1 or protocol.get("unadmitted_fencing") is not True
                or protocol.get("gateway_generation") != attempt["origin_generation"]):
            return None
        value = self._client(context, lifetime, attempt).request_json("POST",
            f'/api/transcribe/attempts/{attempt["submission_id"]}/fence-unadmitted',
            payload=attempt["binding"], maximum=MAX_RESULT_BYTES + 8192)
        lifetime.remaining_seconds(submitted=False)
        return self._receipt(value, attempt)

    def recover(self, context, payload):
        target = self.authority.require_owned(payload["target_operation_id"], context.principal.principal_id)
        attempt = self._attempt(target)
        command, fresh = self._reserve(context, payload, "recover_result")
        if not fresh:
            return self._replay(command, attempt)
        try:
            lifetime = self.lifetime_factory(context)
            if target.document["state"] == "completed":
                result = dict(target.document["result"])
            else:
                attempt, receipt = self._observe(context, target, lifetime, include_result=True) if attempt else (None, None)
                if receipt is None and attempt is not None:
                    receipt = self._fence_unadmitted(context, lifetime, attempt)
                if (receipt is not None and receipt["state"] == "failed"
                        and receipt["reason_code"] == "asr.not_dispatched"
                        and receipt["worker_identity_sha256"] is None):
                    # A prior definitive HTTP refusal already proves rejection.
                    # Preserve that reason/history after the exact private receipt
                    # independently confirms that nothing was dispatched.
                    reason = ("tts.private_rejected" if target.document["state"] == "rejected"
                              and target.document["failure_code"] == "tts.private_rejected"
                              else "tts.private_not_dispatched")
                    self._settle(target, "rejected", failure_code=reason)
                    result = dict(target_operation_id=payload["target_operation_id"],
                                  recovery={"status": "known_rejected", "private_state": "failed", "new_inference": False})
                elif (receipt is not None and receipt["state"] == "failed"
                        and receipt["reason_code"] == "asr.worker_deferred"
                        and isinstance(receipt["worker_identity_sha256"], str)
                        and _DIGEST.fullmatch(receipt["worker_identity_sha256"])):
                    self._settle(target, "rejected", failure_code="tts.private_rejected")
                    result = dict(target_operation_id=payload["target_operation_id"],
                                  recovery={"status": "known_rejected", "private_state": "failed", "new_inference": False})
                elif receipt is None or receipt["state"] != "completed" or not receipt["result_retained"]:
                    result = dict(target_operation_id=payload["target_operation_id"],
                        recovery={"status": "unresolved", "private_state": receipt["state"] if receipt else "unavailable",
                                  "new_inference": False})
                else:
                    result = self._persist(context, receipt["result"], target.document["transcription_identity"],
                        target.document["operation_id"], lifetime, receipt, recovered=True)
                    result["recovery_operation_id"] = payload["operation_id"]
                    result = dict(self._settle(target, "completed", result=result).document["result"])
            if attempt is not None and "transcript_artifact" in result:
                self._verify_saved_result(attempt, result)
                lifetime.remaining_seconds(submitted=False)
            settled = self._settle(command, "completed", result=result)
        except Exception:
            self._settle(command, "indeterminate", failure_code="tts.transcription_recovery_unsettled")
            raise
        result = dict(settled.document["result"])
        if attempt is not None and "transcript_artifact" in result and "retained_result" in result:
            self._acknowledge(context, lifetime, attempt, result)
        return result
