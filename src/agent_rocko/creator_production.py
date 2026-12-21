"""A durable narrated-video recipe over existing project, Speech and render owners.

This is deliberately one explicit recipe, not an arbitrary application-call DSL.
Visual assets are immutable outputs from the existing Omni/Comfy/Media paths.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import threading
import time
import logging
import re
import json

from .application_services import ApplicationPrincipal, ApplicationCapabilityStatus, ApplicationServiceBinding, ApplicationServiceContext, ApplicationServiceError
from .contract_spine.json_value import thaw_json_value
from .vme_production import build_vme_production_project
from .vme_ffmpeg_compiler import _clip_duration as _render_clip_duration, _clip_start as _render_clip_start
from .vme_speech_plan import canonical, fingerprint, speech_batch_plan
from .tts_static_planning import validate_tts_worker_id
from .product_artifacts import ProductArtifactReference, ProductArtifactError, ProductArtifactCancellationError
from .job_document_store import JobDocumentConflict, JobDocumentError
from .log_failure_note import note_failure

SCHEMA = "agent-rocko.creator-production"
_LOG = logging.getLogger(__name__)
_UNREADABLE = "creator_production.record_unreadable"
# The fields status() reads from a saved production (CLI26).
_STATUS_FIELDS = ("project", "state", "stage", "receipts", "failure", "review", "review_token")


def _note_unreadable(checked, words):
    """CLI26: one saved production row that failed its integrity check or lacks the fields a scan reads."""
    note_failure(_UNREADABLE, words, component="creator_production", code=_UNREADABLE,
                 error=checked.error, correlation={"document_id": checked.document_id})


def _nonempty_text(value):
    return isinstance(value, str) and bool(value)


def _listable(checked):
    """CLI26: the verified document of a checked row when list() can show it, else None (damaged or malformed)."""
    row = checked.snapshot
    if row is None:
        return None
    value = row.document
    if not isinstance(value, Mapping) or not _nonempty_text(value.get("owner_id")):
        return None
    ident = value.get("production_id")
    if not _nonempty_text(ident) or row.document_id != "production:" + ident:
        return None
    if any(name not in value for name in _STATUS_FIELDS):
        return None
    if not isinstance(value["project"], Mapping) or not _nonempty_text(value["state"]):
        return None
    return row


def _subtitle_readability_warnings(project):
    """Measure validated subtitle clips; this is not perceptual certification."""
    fast = []
    for clip in project["timeline"]["clips"]:
        if clip.get("source") == "subtitle":
            rate = len(clip["text"]) / _render_clip_duration(clip)
            if rate > 20 + 1e-6:
                fast.append((clip["id"], rate))
    if not fast:
        return []
    names = ", ".join(ident for ident, _ in fast[:8])
    if len(fast) > 8:
        names += f" (and {len(fast) - 8} more)"
    peak = max(rate for _, rate in fast)
    return [f"Subtitle reading speed exceeds 20 characters/s; peak {peak:.2f} characters/s "
            f"in {len(fast)} clip(s). Preserve speech anchors: group adjacent captions, "
            "never stretch cues. This does not verify transcription accuracy or speech "
            f"alignment. Clips: {names}."]


def _caption_alignment_review(artifacts, project, context):
    """Saved timing provenance is evidence to inspect, never acoustic approval."""
    rows, warnings = [], []
    sources = [clip for clip in project['timeline']['clips']
               if clip.get('type') == 'audio' and clip.get('source') == 'tts'
               and clip.get('sidecars', {}).get('timing')]
    cancellation = context.effective_cancellation
    cancel_check = cancellation.is_set if cancellation is not None else None
    for clip in sources[:16]:
        if cancel_check is not None and cancel_check():
            raise InterruptedError('Caption review cancelled or expired')
        identity = clip['sidecars']['timing']
        row = {'clip_id': clip['id'], 'timing_artifact_id': identity,
               'acoustic_alignment_verified': False}
        try:
            manifest = artifacts.require(identity)
            if manifest.media_type != 'application/json' or manifest.size_bytes > 1024 * 1024:
                raise ValueError('Unsupported timing sidecar')
            data = json.loads(b''.join(artifacts.iter_range(identity,
                cancel_check=cancel_check)))
            alignment = data.get('alignment') if isinstance(data, dict) else None
            if not isinstance(alignment, dict) or alignment.get('mode') not in {'source_guided', 'raw_asr'}:
                raise ValueError('Missing alignment provenance')
            row['mode'] = alignment['mode']
            for key in ('source_word_count', 'raw_word_count'):
                value = alignment.get(key)
                if value is not None:
                    if type(value) is not int or not 0 <= value <= 100000:
                        raise ValueError('Invalid alignment count')
                    row[key] = value
            similarity = alignment.get('similarity')
            if similarity is not None:
                if type(similarity) not in (int, float) or not 0 <= similarity <= 1:
                    raise ValueError('Invalid text similarity')
                row['text_similarity'] = similarity
            if row['mode'] == 'source_guided':
                warnings.append(f"Caption provenance for {clip['id']}: source-guided labels may contain "
                    f"estimated timings; source/raw words {row.get('source_word_count', 'unknown')}/"
                    f"{row.get('raw_word_count', 'unknown')}, text similarity "
                    f"{row.get('text_similarity', 'unknown')}. These are not WER, acoustic confidence "
                    "or verified word timings. Check the saved audio independently before approval.")
        except ProductArtifactCancellationError as error:
            raise InterruptedError('Caption review cancelled or expired') from error
        except InterruptedError:
            raise
        except (ProductArtifactError, ValueError, TypeError, OSError, RecursionError):
            row = {'clip_id': clip['id'], 'timing_artifact_id': identity,
                   'mode': 'unavailable', 'acoustic_alignment_verified': False}
            warnings.append(f"Caption provenance for {clip['id']} is unavailable; inspect its saved "
                            "audio and timing artifact before approval. No acoustic pass is implied.")
        if cancel_check is not None and cancel_check():
            raise InterruptedError('Caption review cancelled or expired')
        rows.append(row)
    if len(sources) > 16:
        warnings.append(f"Caption provenance summary includes 16 of {len(sources)} narration clips; "
                        "remaining timing artifacts still require review.")
    return rows, warnings


def _narration_timing_warnings(project, prepared):
    """Fixed-scene recipe narration must fit; ordinary audio mixing is unchanged."""
    if not prepared["script_ids"]:
        return []  # No recipe-generated narration; saved-project review remains required.
    clips = project['timeline']['clips']
    by_id = {clip['id']: clip for clip in clips}
    shots = [(index, shot) for index, shot in enumerate(prepared['plan']['production']['shots'])
             if shot.get('narration', '').strip()]
    scene_ids = {shot.get('id') or f'shot-{index + 1:02d}'
                 for index, shot in enumerate(prepared['plan']['production']['shots'])}
    warnings = []
    intervals = []
    for source_id, (index, shot) in zip(prepared['script_ids'], shots):
        narration = [clip for clip in clips if clip['type'] == 'audio'
                     and clip.get('source') == 'tts' and clip.get('source_clip_id') == source_id]
        visual = by_id.get(shot.get('id') or f'shot-{index + 1:02d}')
        if len(narration) != 1 or visual is None or visual['type'] not in {'image', 'video'}:
            warnings.append(f'Narration timing: {source_id} needs its saved audio and scene.')
            continue
        audio = narration[0]
        start = _render_clip_start(audio)
        end = start + _render_clip_duration(audio)
        visual_start = _render_clip_start(visual)
        # A repaired scene can contain multiple short pieces. Count continuous
        # coverage on its visual track, stopping at gaps or the next scene.
        # IDs identify planned scene anchors, never imply copy membership.
        next_start = min((_render_clip_start(clip)
                          for ident, clip in by_id.items()
                          if ident in scene_ids and ident != visual['id']
                          and _render_clip_start(clip) > visual_start),
                         default=float('inf'))
        visual_end = visual_start
        for piece in sorted((clip for clip in clips if clip['type'] in {'image', 'video'}
                             and clip.get('track', 0) == visual.get('track', 0)
                             and (clip['id'] == visual['id'] or clip['id'] not in scene_ids)),
                            key=lambda clip: _render_clip_start(clip)):
            piece_start = _render_clip_start(piece)
            if piece_start < visual_start:
                continue
            if piece_start >= next_start or piece_start > visual_end + .001:
                break
            length = _render_clip_duration(piece)
            visual_end = max(visual_end, min(piece_start + length, next_start))
        if start < visual_start - .001 or end > visual_end + .001:
            warnings.append(f'Narration timing: {source_id} exceeds its scene. Extend/move the '
                            'scene and later narration/captions together; reuse saved audio.')
        intervals.append((start, end, source_id))
        for caption in clips:
            if caption.get('source') != 'subtitle' or caption.get('source_clip_id') != source_id:
                continue
            caption_start = _render_clip_start(caption)
            if caption_start < start - .2 or caption_start + _render_clip_duration(caption) > end + .2:
                warnings.append(f'Narration timing: caption {caption["id"]} is outside its audio.')
    intervals.sort()
    for previous, current in zip(intervals, intervals[1:]):
        if previous[1] > current[0] + .001:
            warnings.append(f'Narration timing: {previous[2]} overlaps {current[2]}. '
                            'Move the later narration, scene and captions together.')
    return warnings


def _production_device(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("Speech device must be cpu, cuda or cuda:N")
    device = value.strip().lower()
    if device == "cuda":
        device = "cuda:0"
    if device != "cpu" and not re.fullmatch(r"cuda:\d+", device):
        raise ValueError("Speech device must be cpu, cuda or cuda:N")
    return device


class CreatorProductionRuntime:
    def __init__(self, authority, speech_runtime, render_runtime, store):
        self.authority, self.speech, self.render, self.store = authority, speech_runtime, render_runtime, store
        self.manage = None
        self.completion_delivery = None
        self.stage_delivery = None
        self._lock = threading.RLock()
        self._active = None
        self._thread = None
        self._stop = threading.Event()
        self._accepting = True

    def bind(self, tts_manage, *, completion_delivery=None):
        if tts_manage.capability_id != "tts.manage" or self.manage is not None:
            raise ValueError("Production requires one exact Speech management binding")
        self.manage = tts_manage
        self.completion_delivery = completion_delivery

    def _save(self, row, **changes):
        with self._lock:
            current = self.store.load(row.document_id)
            if current.revision != row.revision:
                before, after = thaw_json_value(row.document), thaw_json_value(current.document)
                # A cancellation latch may arrive between two producer saves.
                # Preserve it without rebasing any changed work or receipts.
                before.pop('stage_auto_stopped', None)
                after.pop('stage_auto_stopped', None)
                if before != after:
                    raise JobDocumentConflict('Production changed before its checkpoint was saved')
                row = current
            return self.store.save(row.document_id, {**thaw_json_value(row.document), **changes}, expected_revision=row.revision,
                command_id=f"{row.document_id}:revision:{row.revision+1}")

    def _latch_stage_stop(self, production_id, owner, *, expected_stage_delivery=None):
        with self._lock:
            current = self._load(production_id, owner)
            if (expected_stage_delivery is not None
                    and thaw_json_value(current.document.get('stage_delivery')) != expected_stage_delivery):
                # An old automatic attempt cannot stop newly authorized work.
                return current
            if current.document.get('stage_auto_stopped'):
                return current
            return self._save(current, stage_auto_stopped=True)

    def _load(self, production_id, owner):
        production_id = self.speech._id(production_id)
        row = self.store.load("production:"+production_id)
        if row.document_schema != SCHEMA or row.document["owner_id"] != owner:
            raise ApplicationServiceError("production.not_found", "Production was not found", status=404)
        return row

    def _saved_project_preview(self, context, plan):
        from .vme_application_services import _selector
        if set(plan) - {"source_project", "expected_revision", "render", "timeout_seconds", "source_render_operation_id"}:
            raise ValueError("Saved-project plans accept source_project, expected_revision, render, timeout_seconds and an optional source_render_operation_id")
        selector = _selector({"project": plan["source_project"]})
        if selector["kind"] != "named":
            raise ValueError("Save the project with a name before starting its background production")
        current = self.authority.load(selector)
        self.authority._expected(plan, current)
        render, timeout = plan.get("render", True), plan.get("timeout_seconds", 1800)
        if type(render) is not bool or type(timeout) is not int or not 30 <= timeout <= 7200:
            raise ValueError("Choose a boolean render option and a 30-7200 second time limit")
        if len(canonical(current["project"])) > 1024**2:
            raise ValueError("Saved project exceeds the background recipe's 1 MiB limit; direct rendering remains available")
        source_render = None
        if "source_render_operation_id" in plan:
            if not render:
                raise ValueError("An existing render requires render=true")
            from .vme_render_runtime import _identifier
            operation_id = _identifier(plan["source_render_operation_id"], "source_render_operation_id", maximum=160)
            source_render = self.render.operation(operation_id, context.principal.principal_id)
            if (source_render["selector"] != selector
                    or source_render["project_revision"] != current["revision"]
                    or source_render["project_change_token"] != current["change_token"]
                    or source_render["project_sha256"] != fingerprint(current["project"])):
                raise ValueError("Existing render must belong to this exact saved project revision")
            if source_render["state"] not in {"queued", "running", "completed"}:
                raise ValueError("Recover the existing render before adopting it; failed or uncertain work is not rerun")
        return {"plan": thaw_json_value(plan), "document": current["project"],
            **({"source_render": {key: source_render[key] for key in
                ("operation_id", "project_revision", "project_change_token", "project_sha256", "state")}}
               if source_render is not None else {}),
            "source_project": {"selector": selector, "revision": current["revision"],
                               "change_token": current["change_token"], "sha256": fingerprint(current["project"])},
            "script_ids": [], "speech_options": {}, "setup": {"mode": "existing"}, "captions": False,
            "render": render, "timeout_seconds": timeout,
            "warnings": ["Existing project and media are reused without synthesis or edits. Review current audio, captions and visuals; adoption is not perceptual approval."],
            "review_required": True, "provider_calls": False, "starts_process": False}

    def preview(self, context, payload):
        plan = payload.get("plan")
        if isinstance(plan, Mapping) and "source_project" in plan:
            return self._saved_project_preview(context, plan)
        if not isinstance(plan, Mapping) or set(plan)-{"project_name", "production", "speech", "setup", "captions", "render", "timeout_seconds", "normalize_narration"}:
            raise ValueError("Production plan has unsupported fields")
        if len(canonical(plan)) > 1024**2:
            raise ValueError("Production plan exceeds 1 MiB")
        name = plan.get("project_name")
        if not isinstance(name, str) or not name:
            raise ValueError("Choose a new project name")
        built = build_vme_production_project(self.authority.artifacts, plan.get("production"), project_name=name)
        document = built["project"]
        scripts = []
        used = {clip['id'] for clip in document['timeline']['clips']}
        script_track = next(track for track in range(201) if track not in {row['track'] for row in document['timeline']['tracks']})
        cursor = 0
        # Shot narration is already validated by the production compiler.
        for index, shot in enumerate(plan["production"]["shots"]):
            text = shot.get("narration", "").strip()
            if text:
                script_id = "production-script-"+str(index)
                while script_id in used:
                    script_id += "x"
                used.add(script_id)
                scripts.append({"id": script_id, "type": "text", "track": script_track,
                    "timeline_start": cursor, "duration": shot.get("duration", 5), "text": text, "source": "production_script"})
            cursor += shot.get("duration", 5)
        if scripts:
            document["timeline"]["tracks"].append({"track": script_track, "type": "text", "name": "Narration script"})
            document["timeline"]["clips"].extend(scripts)
        captions = plan.get("captions", True)
        render = plan.get("render", True)
        timeout = plan.get("timeout_seconds", 1800)
        if type(captions) is not bool or type(render) is not bool or type(timeout) is not int or not 30 <= timeout <= 7200:
            raise ValueError("Choose boolean caption/render options and a 30-7200 second time limit")
        if captions and scripts:
            # Decorative scene labels must not share the spoken-subtitle lane.
            for clip in document['timeline']['clips']:
                if clip['id'].startswith('caption-'):
                    for keyframe in clip.get('keyframes', []):
                        if keyframe['property'] == 'text.y':
                            for point in keyframe['points']:
                                point['value'] = 0.12
        setup = plan.get("setup", {"mode": "existing"})
        if not isinstance(setup, Mapping) or set(setup)-{"mode", "device", "precision"} or setup.get("mode") not in {"existing", "dedicated"}:
            raise ValueError("Setup must select existing or dedicated Speech workers")
        caption_track = next(track for track in range(201) if track not in {row['track'] for row in document['timeline']['tracks']})
        speech_options = {"scope": "selected", "clip_ids": [row["id"] for row in scripts], "speech": plan.get("speech", {}),
            "placement": {"captions": captions, "replace_source_text": captions, "audio_track": 1, "subtitle_track": caption_track}, "timeout_seconds": timeout}
        if captions and scripts:
            # Speech sizes are output pixels; scale the 1080p short edge across aspect ratios.
            speech_options["placement"]["text_style"] = {"font_size": max(12, min(240, round(
                38 * min(document["output"]["width"], document["output"]["height"]) / 1080)))}
        normalize = plan.get("normalize_narration", False)
        if type(normalize) is not bool:
            raise ValueError("normalize_narration must be boolean")
        if normalize:
            speech_options["placement"]["normalize_audio"] = True
        warnings = list(built['warnings'])
        if captions and scripts and any(c['id'].startswith('caption-') for c in document['timeline']['clips']):
            warnings.append('Scene labels appear above spoken subtitles. To use only narration subtitles, omit per-shot caption text; both are optional and editable.')
        if scripts:
            selected = speech_batch_plan(document, speech_options)
            if setup["mode"] == "existing":
                warnings.append(
                    "Existing Speech setup requires a suitable loaded, ready worker. "
                    "This preview does not verify worker readiness. Inspect Speech "
                    "status/workers before start; connect the installed gateway and "
                    "load an installed model if needed, or plan dedicated capacity."
                )
            if setup["mode"] == "dedicated":
                if any(item['request'].get('worker_id') for item in selected['items']):
                    raise ValueError('Extra Speech capacity cannot be combined with a fixed worker ID')
                # Bind an explicit device, not a worker incarnation. Saved batches
                # retain this constraint when a replacement worker is needed.
                capacity_device = _production_device(setup.get("device"))
                speech_device = _production_device(selected["items"][0]["request"].get("device"))
                if capacity_device and speech_device and capacity_device != speech_device:
                    raise ValueError("Speech setup and narration device settings conflict")
                device = capacity_device or speech_device
                if device is not None:
                    setup = {**thaw_json_value(setup), "device": device}
                    speech_options["speech"] = thaw_json_value(speech_options["speech"])
                    speech_options["speech"]["request"] = {
                        **speech_options["speech"].get("request", {}), "device": device}
                    selected = speech_batch_plan(document, speech_options)
            for item in selected["items"]:
                self.speech.tts.handler(context, {"action": "dry_run", "model": item["model"], "request": item["request"],
                    **({"consent": item["consent"]} if item["consent"] is not None else {})})
            if setup["mode"] == "dedicated":
                review = self.manage.handler(context, {"action": "worker_spawn", "model": selected["items"][0]["model"],
                    "device": setup.get("device"), "precision": setup.get("precision", "auto"), "dry_run": True})
                if review.get('capacity_preflight', {}).get('reason'):
                    warnings.append(review['capacity_preflight']['reason'])
        return {"plan": thaw_json_value(plan), "document": document, "speech_options": thaw_json_value(speech_options),
            "script_ids": [row["id"] for row in scripts], "setup": thaw_json_value(setup), "captions": captions,
            "render": render, "timeout_seconds": timeout, "warnings": warnings,
            "review_required": True, "provider_calls": False, "starts_process": False}

    def start(self, context, payload):
        ident = self.speech._id(payload.get("production_id"))
        owner = context.principal.principal_id
        request_hash = fingerprint(payload.get("plan"))
        with self._lock:
            try:
                row = self._load(ident, owner)
            except KeyError:
                row = None
            if row is not None:
                if row.document["request_sha256"] != request_hash:
                    raise ApplicationServiceError("production.conflict", "Production ID was used for another plan", status=409)
                return self.status(ident, owner)
            self._admission()
            # CLI26: a damaged or malformed saved row still holds its slot toward the limit.
            saved = self.store.enumerate_current_checked(document_schema=SCHEMA, limit=100)
            for checked in saved:
                if checked.snapshot is None:
                    _note_unreadable(checked, "A saved production record failed its integrity check; it was left "
                                     "as saved and still counts toward the production limit.")
            if len(saved) >= 100:
                raise ValueError("Forget completed production records before starting another")
            prepared = self.preview(context, payload)
            source = prepared.get("source_project")
            if source is not None:
                selector = source["selector"]
                # The request is exact, while later manual edits still require
                # the existing fresh review token before any render.
                current = self.authority.load(selector)
                if (current["revision"], current["change_token"], fingerprint(current["project"])) != (
                        source["revision"], source["change_token"], source["sha256"]):
                    raise ValueError("Saved project changed before production admission; review it again")
            else:
                selector = {"kind": "named", "name": prepared["plan"]["project_name"]}
                # New builder projects keep the original no-overwrite boundary.
                try:
                    self.authority.load(selector)
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("Choose a new project name; an existing project will not be overwritten")
            origin = self.completion_delivery.origin(context) if self.completion_delivery is not None else None
            stage_intent = self.stage_delivery.enroll(context, dict(production_id=ident,
                owner_id=context.principal.principal_id, request_sha256=request_hash)) if self.stage_delivery is not None else None
            receipts = {}
            if "source_render" in prepared:
                adopted = prepared["source_render"]
                receipts = {"adopted_render": adopted, "render_attempts": [{
                    "operation_id": adopted["operation_id"], "revision": adopted["project_revision"],
                    "change_token": adopted["project_change_token"], "state": adopted["state"]}]}
            row = self.store.create("production:"+ident, {"production_id": ident, "owner_id": owner,
                "request_sha256": request_hash, "prepared": prepared, "state": "pending", "stage": "project",
                "project": selector, "receipts": receipts, "failure": None,
                "review": None, "review_token": None, "approved_review": None,
                **({"chat_delivery_origin": origin} if origin is not None else {}),
                **({"stage_delivery": stage_intent} if stage_intent is not None else {})},
                document_schema=SCHEMA, document_schema_version=1, command_id="production:"+ident+":create")
            self._pin_inputs(row)
            self._launch(row, context)
        return self.status(ident, owner)

    def _admission(self):
        if not self._accepting or self._active is not None:
            raise ApplicationServiceError("production.busy", "A production is running or shutting down", status=409)

    def _launch(self, row, context, *, retry_failed=False):
        self._admission()
        self._active = row.document["production_id"]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._work, args=(row.document_id, context, self._stop, retry_failed), name="creator-production", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            self._thread = None
            self._active = None
            raise

    def _receipt(self, row, stage, value):
        receipts = {**thaw_json_value(row.document["receipts"]), stage: thaw_json_value(value)}
        return self._save(row, receipts=receipts, stage=stage, failure=None)

    def _owns_render(self, row, operation_id):
        # Adoption observes already-started work. It does not transfer that
        # request's cancellation authority to this production or Full auto root.
        return row.document['receipts'].get('adopted_render', {}).get('operation_id') != operation_id

    def _render_ids(self, row):
        attempts = row.document['receipts'].get('render_attempts', [])
        return [attempt['operation_id'] for attempt in attempts] or [
            'production-render-' + fingerprint(row.document_id)[:40]]

    def _render_attempt(self, row, review, rendered, *, retry_failed):
        attempts = thaw_json_value(row.document['receipts'].get('render_attempts', []))
        if attempts and rendered is not None:
            attempts[-1]['state'] = rendered['state']
        if not attempts and rendered is not None:
            attempts.append({'operation_id': rendered['operation_id'], 'revision': review['revision'],
                'change_token': review['change_token'], 'state': rendered['state']})
        # An adopted job already exists under its exact owner. Never recreate
        # it when its record disappears or its outcome cannot be confirmed.
        if rendered is None and not self._owns_render(row, self._render_ids(row)[-1]):
            raise ApplicationServiceError('production.render_paused',
                'The adopted render is unavailable. Recover its original ID before resuming.', status=409)
        if (attempts and rendered is not None
                and (attempts[-1]['revision'], attempts[-1]['change_token']) !=
                    (review['revision'], review['change_token'])):
            raise ApplicationServiceError('production.render_paused',
                'The saved render is from a different reviewed revision. Start a new production for the edited project.', status=409)
        new = not attempts
        if attempts and rendered is None and (attempts[-1]['revision'] != review['revision']
                                              or attempts[-1]['change_token'] != review['change_token']):
            # No operation was admitted under this request. Retain its identity
            # rather than reusing it for different project content.
            attempts[-1]['state'] = 'superseded_before_admission'
            new = True
        if rendered is not None and rendered['state'] in {'failed', 'cancelled'}:
            if not self._owns_render(row, rendered['operation_id']):
                raise ApplicationServiceError('production.render_paused',
                    'The adopted render failed or was cancelled. Adopted renders are observed only; '
                    'start a new production if you want a new render.', status=409)
            if not retry_failed:
                raise ApplicationServiceError('production.render_paused',
                    'Render failed or was cancelled. Inspect the saved render ID, then resume '
                    'with retry_failed=true for one new bounded attempt using saved media.', status=409)
            new = True
        elif rendered is not None and rendered['state'] == 'indeterminate':
            raise ApplicationServiceError('production.render_paused',
                'Render outcome is uncertain. Recover the saved render ID, then resume; '
                'an uncertain attempt cannot start another render.', status=409)
        if new:
            if len(attempts) >= 4:
                raise ApplicationServiceError('production.render_retry_limit',
                    'Production render attempt limit reached. Saved project and media remain available.', status=409)
            number = len(attempts) + 1
            operation_id = 'production-render-' + fingerprint(
                row.document_id if number == 1 else [row.document_id, number])[:40]
            attempts.append({'operation_id': operation_id, 'revision': review['revision'],
                'change_token': review['change_token'], 'state': 'prepared'})
            if rendered is not None and rendered['state'] in {'failed', 'cancelled'}:
                rendered = None
        # Save the exact request before dispatch. A crash/lost response keeps the
        # same ID, and no fresh attempt is inferred from uncertainty.
        row = self._save(row, receipts={**thaw_json_value(row.document['receipts']), 'render_attempts': attempts}, stage='render', failure=None)
        return row, attempts[-1], rendered

    def _save_render_state(self, row, state):
        attempts = thaw_json_value(row.document['receipts']['render_attempts'])
        attempts[-1]['state'] = state
        return self._save(row, receipts={**thaw_json_value(row.document['receipts']), 'render_attempts': attempts}, stage='render', failure=None)

    def _call_manage(self, context, payload):
        return thaw_json_value(self.manage.handler(context, payload))

    def _pin_inputs(self, row):
        for media in row.document['prepared']['document']['media_bin']:
            artifact_id = media['artifact_id']
            ident = row.document['production_id']
            self.authority.artifacts.ensure_reference(ProductArtifactReference(
                reference_id='production:'+fingerprint([ident, artifact_id])[:48], artifact_id=artifact_id,
                owner_kind='operation', owner_id=ident, purpose='creator-production-input', created_at_ns=1, retain_until_ns=None))

    def _child_status(self, row):
        request = row.document['receipts'].get('speech_request')
        if request:
            try:
                return self.speech.status(request['batch_id'], row.document['owner_id'])
            except KeyError:
                pass
        return None

    def _workers(self, context):
        workers = self._call_manage(context, {'action': 'workers'}).get('upstream', {}).get('workers')
        if not isinstance(workers, list) or any(not isinstance(worker, dict) or not isinstance(worker.get('worker_id'), str) for worker in workers):
            raise ValueError('Speech worker inventory is unavailable')
        return workers

    @staticmethod
    def _checkpoint(context):
        if context.effective_cancellation.is_set():
            raise InterruptedError('Production stopped or reached its time limit')

    def _cleanup(self, row, context):
        receipts = row.document["receipts"]
        if "setup" not in receipts or "cleanup" in receipts:
            return row
        worker_id = receipts["setup"].get("worker_id")
        if worker_id is None:
            return self._receipt(row, "cleanup", {"owned_worker": None, "shared_workers_preserved": True})
        cleanup = ApplicationServiceContext(request_id=context.request_id+":cleanup", principal=context.principal,
            deadline_monotonic_ns=time.monotonic_ns()+15*10**9)
        workers = self._workers(cleanup)
        if any(worker.get("worker_id") == worker_id for worker in workers):
            operation = "production-stop-"+fingerprint([row.document_id, worker_id])[:40]
            self._call_manage(cleanup, {"action": "worker_stop", "worker_id": worker_id, "dry_run": False,
                "confirmation": "worker_stop:"+worker_id, "operation_id": operation, "idempotency_key": operation})
            workers = self._workers(cleanup)
            if any(worker.get("worker_id") == worker_id for worker in workers):
                raise RuntimeError("Owned Speech worker cleanup is not confirmed")
        return self._receipt(row, "cleanup", {"owned_worker": worker_id, "stopped": True, "shared_workers_preserved": True})

    def _work(self, document_id, original_context, stop, retry_failed=False):
        context = None
        try:
            row = self.store.load(document_id)
            prepared = row.document["prepared"]
            ident = row.document["production_id"]
            remaining = prepared["timeout_seconds"]
            if (self.stage_delivery is not None and row.document.get("stage_delivery")
                    and original_context.mediated_workload_id is not None):
                remaining = min(remaining, self.stage_delivery.remaining_seconds(row))
                if remaining <= 0:
                    raise TimeoutError("Original production task deadline expired")
            context = ApplicationServiceContext(request_id=ident, principal=original_context.principal,
                deadline_monotonic_ns=time.monotonic_ns()+int(remaining*10**9), cancel_event=stop)
            row = self._save(row, state="running", failure=None)
            self._checkpoint(context)
            self._pin_inputs(row)
            if prepared.get("source_project") is not None:
                if "adopted_project" not in row.document["receipts"]:
                    row = self._receipt(row, "adopted_project", thaw_json_value(prepared["source_project"]))
            elif "project" not in row.document["receipts"]:
                receipt = self.authority.create_named(owner_id=row.document["owner_id"], payload={"project": dict(row.document["project"]),
                    "command_id": ident+":project", "idempotency_key": ident+":project", "document": thaw_json_value(prepared["document"])})
                row = self._receipt(row, "project", receipt)
            if prepared["script_ids"] and "speech" not in row.document["receipts"]:
                self._checkpoint(context)
                # A prior generation attempt always releases its extra capacity.
                # Job identities address the shared model pool, not ephemeral
                # worker handles, so resume can reuse results after a restart.
                if 'cleanup' in row.document['receipts']:
                    receipts = thaw_json_value(row.document['receipts'])
                    history = receipts.get('setup_history', []) + [receipts.pop('setup')]
                    if len(history) >= 8:
                        raise ValueError('Production setup retry limit reached; saved results remain available')
                    receipts.pop('cleanup')
                    receipts['setup_history'] = history
                    row = self._save(row, receipts=receipts)
                if "setup" not in row.document["receipts"]:
                    row = self._save(row, stage='setup')
                    if prepared["setup"]["mode"] == "dedicated":
                        operation = "production-spawn-"+fingerprint([document_id, len(row.document['receipts'].get('setup_history', []))])[:40]
                        row = self._receipt(row, 'setup_request', {'operation_id': operation})
                        result = self._call_manage(context, {"action": "worker_spawn", "model": prepared["speech_options"]["speech"]["model"],
                            "device": prepared["setup"].get("device"), "precision": prepared["setup"].get("precision", "auto"),
                            "dry_run": False, "operation_id": operation, "idempotency_key": operation})
                        worker_id = validate_tts_worker_id(result["upstream"].get("worker_id"))
                        if worker_id is None:
                            raise ValueError("Dedicated worker response omitted its identity")
                        row = self._receipt(row, "setup", {"worker_id": worker_id, "operation_id": operation})
                    else:
                        row = self._receipt(row, "setup", {"worker_id": None, "mode": "existing"})
                if "speech_request" not in row.document["receipts"]:
                    current = self.authority.load(row.document["project"])
                    options = thaw_json_value(prepared["speech_options"])
                    request = {"action": "start", "batch_id": "production-speech-"+fingerprint(document_id)[:40],
                        "project": dict(row.document["project"]), "expected_revision": current["revision"], "options": options}
                    row = self._receipt(row, "speech_request", request)
                request = thaw_json_value(row.document["receipts"]["speech_request"])
                row = self._save(row, stage='speech')
                self._checkpoint(context)
                result = self.speech.start(context, request)
                if not result['active'] and result['state'] not in {'completed', 'project_conflict'}:
                    result = self.speech.resume(context, {'batch_id': result['batch_id'], 'retry_failed': retry_failed})
                while result["active"]:
                    if context.effective_cancellation.is_set():
                        self.speech.cancel(context, result["batch_id"])
                        raise InterruptedError("Production stopped")
                    stop.wait(.75)
                    result = self.speech.status(result["batch_id"], row.document["owner_id"])
                if result["state"] != "completed":
                    row = self._cleanup(row, context)
                    self._save(row, state="speech_paused", stage="speech", failure="Speech needs attention. Open its saved batch, resume or retry confirmed failures, then resume this production.")
                    return
                row = self._receipt(row, "speech", result)
            self._checkpoint(context)
            if prepared.get("source_project") is None and "scripts_removed" not in row.document["receipts"]:
                current = self.authority.load(row.document["project"])
                scripts = set(prepared["script_ids"])
                commands = [{"type": "remove_clip", "clip_id": clip["id"]} for clip in current["project"]["timeline"]["clips"] if clip["id"] in scripts]
                if commands:
                    receipt = self.speech.timeline.handler(context, {"action": "apply", "project": dict(row.document["project"]),
                        "expected_revision": current["revision"], "command_id": ident+":scripts", "idempotency_key": ident+":scripts",
                        "command": {"type": "compound", "commands": commands}})
                else:
                    receipt = {"removed": 0}
                row = self._receipt(row, "scripts_removed", receipt)
            row = self._cleanup(row, context)
            current = self.authority.load(row.document["project"])
            try:
                rendered = self.render.operation(self._render_ids(row)[-1], row.document['owner_id'])
            except KeyError:
                rendered = None
            approved = row.document['approved_review']
            if (approved is not None and approved['change_token'] != current['change_token']
                    and (rendered is None or rendered['state'] in {'failed', 'cancelled'})):
                row = self._save(row, approved_review=None)
            if row.document["approved_review"] is None:
                alignment, alignment_warnings = _caption_alignment_review(self.authority.artifacts, current["project"], context)
                review = {"project": dict(row.document["project"]), "revision": current["revision"], "change_token": current["change_token"],
                    "audio": [item["result"] for item in row.document["receipts"].get("speech", {}).get("items", [])],
                    "caption_alignment": alignment,
                    "warnings": [*prepared["warnings"], *alignment_warnings, *_subtitle_readability_warnings(current["project"]),
                                 *_narration_timing_warnings(current['project'], prepared)], "perceptual_review": "required", "render_requested": prepared["render"]}
                self._save(row, state="awaiting_review", stage="review", review=review, review_token=fingerprint(review))
                return
            if prepared["render"] and "render" not in row.document["receipts"]:
                row = self._save(row, stage='render')
                self._checkpoint(context)
                review = row.document["approved_review"]
                row, attempt, rendered = self._render_attempt(row, review, rendered, retry_failed=retry_failed)
                operation_id = attempt['operation_id']
                try:
                    if rendered is None:
                        rendered = self.render.render(row.document["project"], expected_revision=attempt["revision"], expected_change_token=None,
                            operation_id=operation_id, owner_id=row.document["owner_id"], idempotency_key=operation_id,
                            request_cancellation=context.effective_cancellation, deadline_monotonic_ns=context.deadline_monotonic_ns,
                            **({'chat_delivery_origin': thaw_json_value(row.document['chat_delivery_origin'])}
                               if 'chat_delivery_origin' in row.document else {}))
                    row = self._save_render_state(row, rendered['state'])
                finally:
                    if self.completion_delivery is not None:
                        try:
                            self.render.operation(operation_id, row.document['owner_id'])
                        except KeyError:
                            pass  # Confirmed absence is not a delivered render.
                        else:
                            # Admission may commit before its response or the
                            # producer receipt is lost. Enroll that exact ID;
                            # never regenerate or capture a new conversation.
                            self.completion_delivery.track(operation_id)
                while rendered["state"] not in {"completed", "failed", "cancelled", "indeterminate"}:
                    if context.effective_cancellation.is_set():
                        if self._owns_render(row, operation_id):
                            self.render.cancel(operation_id, row.document["owner_id"])
                        raise InterruptedError("Production stopped during render")
                    stop.wait(.75)
                    rendered = self.render.operation(operation_id, row.document["owner_id"])
                row = self._save_render_state(row, rendered['state'])
                if rendered["state"] != "completed":
                    self._render_attempt(row, review, rendered, retry_failed=False)
                row = self._receipt(row, "render", rendered)
            self._save(row, state="completed", stage="complete", failure=None)
        except BaseException as exc:
            _LOG.exception('Creator production paused: %s', document_id)
            try:
                row = self.store.load(document_id)
                message = exc.message if isinstance(exc, ApplicationServiceError) else "Production paused; saved stage results are retained. Inspect the current stage before resuming."
                state = "paused"
                if context is not None:
                    try:
                        request = row.document['receipts'].get('speech_request')
                        child_status = self._child_status(row)
                        if child_status and child_status['active']:
                            cleanup_context = ApplicationServiceContext(request_id=context.request_id+':cancel', principal=context.principal,
                                deadline_monotonic_ns=time.monotonic_ns()+15*10**9)
                            self.speech.cancel(cleanup_context, request['batch_id'])
                            child = self.speech._thread
                            if child is not None:
                                child.join(10)
                            if self.speech.status(request['batch_id'], row.document['owner_id'])['active']:
                                raise RuntimeError('Speech cancellation has not finished')
                        row = self._cleanup(row, context)
                        if 'setup_request' in row.document['receipts'] and 'setup' not in row.document['receipts']:
                            raise RuntimeError('Extra worker creation needs recovery')
                    except Exception:
                        state = "cleanup_required"
                        message = "Owned worker cleanup is not confirmed. Inspect Speech workers and the saved batch before resuming."
                self._save(row, state=state, failure=message)
            except Exception:
                pass
        finally:
            with self._lock:
                self._active = None

    def status(self, ident, owner):
        with self._lock:
            row = self._load(ident, owner)
            value = row.document
            active = self._active == ident
            state = value["state"] if active or value["state"] not in {"pending", "running"} else "paused"
            return {"production_id": ident, "project": dict(value["project"]), "state": state, "stage": value["stage"], "active": active,
                "receipts": thaw_json_value(value["receipts"]), "failure": value["failure"],
                "review": thaw_json_value(value["review"]), "review_token": value["review_token"],
                "automatic_continuation": {"enrolled": bool(value.get("stage_delivery")),
                    "stop_requested": bool(value.get("stage_auto_stopped", False))}}

    def wait_for_checkpoint(self, context, ident, seconds):
        # Waiting only observes the already-admitted worker. It holds no copy,
        # producer or resource lock and cannot cancel or resume that worker.
        until = time.monotonic() + seconds
        while True:
            if context.cancelled():
                raise ApplicationServiceError('capability.cancelled', 'Capability request was cancelled', status=409)
            if context.deadline_expired():
                raise ApplicationServiceError('capability.deadline_exceeded', 'Capability request deadline expired', status=408)
            with self._lock:
                active = self._active == ident
            remaining = until - time.monotonic()
            if not active or remaining <= 0:
                return
            time.sleep(min(0.1, remaining))

    def summary(self, ident, owner):
        value = self.status(ident, owner)
        render = value['receipts'].get('render', {})
        if not render and value['receipts'].get('render_attempts'):
            attempt = value['receipts']['render_attempts'][-1]
            try:
                render = self.render.operation(attempt['operation_id'], owner)
            except KeyError:
                render = {'operation_id': attempt['operation_id'], 'state': attempt['state']}
        output = (render.get('result') or {}).get('output_artifact')
        # Only a saved, successful render establishes a finished video. Audio,
        # a queued operation or a review token never substitutes for that proof.
        if value['state'] != 'completed' or render.get('state') != 'completed':
            output = None
        review = value['review']
        return {**{key: value[key] for key in ('production_id', 'project', 'state', 'stage', 'active', 'failure', 'review_token')},
            'summary': True, 'output_artifact': output,
            'automatic_continuation': value['automatic_continuation'],
            'render_operation_id': render.get('operation_id'), 'render_state': render.get('state'),
            'review': None if review is None else {key: review[key] for key in
                ('revision', 'change_token', 'perceptual_review', 'render_requested', 'warnings')},
            'checks': 'Completed generation/render receipts are not independent perceptual approval.'}

    def binding(self, *, fabric=None):
        def allowed(context, row, *, control=False):
            actor = context.principal.principal_id
            owner = row.document.get("owner_id")
            if not _nonempty_text(owner):
                return False
            if actor == owner:
                return True
            # Human access to a model-created recipe uses existing explicit
            # capsule grants. It never maps arbitrary owners to the local user,
            # shares user-owned recipes, or lends one model another's identity.
            if (fabric is None or not context.principal.authenticated
                    or actor.startswith("capsule/") or not owner.startswith("capsule/")):
                return False
            permissions = ("read_content", "control_lifecycle") if control else ("read_content",)
            try:
                return all(fabric.capsule_permission_allowed(principal_id=actor,
                    capsule_id=owner.removeprefix("capsule/"), permission=permission) for permission in permissions)
            except KeyError:
                return False

        def status():
            return ApplicationCapabilityStatus("vme.production", "available", "ready", "qualified_with_limits", self._accepting,
                reason="Durable narrated-video recipe; visual assets come from existing Omni/Comfy/Media; explicit review precedes render")

        def handle(context, payload):
            action = payload.get("action")
            fields = {"preview": {"plan"}, "start": {"production_id", "plan"}, "status": {"production_id", "summary", "wait_seconds"},
                "resume": {"production_id", "retry_failed"}, "cancel": {"production_id"}, "approve": {"production_id", "expected_review_token", "notes"},
                "list": {"after_document_id", "limit"}, "forget": {"production_id", "confirmation"}}
            if action not in fields or set(payload)-fields[action]-{"action"}:
                raise ApplicationServiceError("production.invalid_request", "Production action or fields are unsupported")
            owner = context.principal.principal_id
            try:
                if action == "preview":
                    return self.preview(context, payload)
                if action == "start":
                    return self.start(context, payload)
                if action == "list":
                    limit = payload.get("limit", 100)
                    if type(limit) is not int or not 1 <= limit <= 100:
                        raise ValueError("Production page limit must be between 1 and 100")
                    # Capsules read their own indexed records. A human may also
                    # see explicitly delegated capsule work; filter each row.
                    indexed_owner = owner if fabric is None or owner.startswith("capsule/") else None
                    # CLI26: a damaged or malformed row is noted and skipped; the healthy ones still list.
                    # Cursors stay plain document ids.
                    page = self.store.enumerate_current_checked(document_schema=SCHEMA, owner_id=indexed_owner,
                        after_document_id=payload.get("after_document_id"), limit=limit)
                    has_more = len(page) == limit and bool(self.store.enumerate_current_checked(
                        document_schema=SCHEMA, owner_id=indexed_owner,
                        after_document_id=page[-1].document_id, limit=1))
                    productions = []
                    for checked in page:
                        row = _listable(checked)
                        if row is None:
                            _note_unreadable(checked, "A saved production record could not be read or lacks "
                                             "required fields; it was left as saved and not listed.")
                            continue
                        if not allowed(context, row):
                            continue
                        ident = row.document["production_id"]
                        try:
                            state = self.status(ident, row.document["owner_id"])["state"]
                        except (JobDocumentError, ApplicationServiceError, KeyError, TypeError, ValueError):
                            _note_unreadable(checked, "A saved production record could not be read or lacks "
                                             "required fields; it was left as saved and not listed.")
                            continue
                        productions.append({"production_id": ident,
                            "project": thaw_json_value(row.document["project"]), "state": state})
                    return {"productions": productions,
                        "next_cursor": page[-1].document_id if has_more else None}
                summary = payload.get("summary", False)
                if type(summary) is not bool:
                    raise ValueError("summary must be a boolean")
                wait_seconds = payload.get('wait_seconds', 0)
                if type(wait_seconds) is not int or not 0 <= wait_seconds <= 20:
                    raise ValueError('wait_seconds must be an integer between 0 and 20')
                ident = payload.get("production_id")
                with self._lock:
                    row = self.store.load("production:"+self.speech._id(ident))
                    if row.document_schema != SCHEMA or not allowed(context, row, control=action != "status"):
                        raise ApplicationServiceError("production.not_found", "Production was not found", status=404)
                    actor = owner
                    owner = row.document["owner_id"]
                    if actor != owner and action != "status":
                        # Child operations retain their saved owner. Only an
                        # authenticated human who passed the grant checks can
                        # request this delegation; preserve scopes and stops.
                        context = replace(context, principal=ApplicationPrincipal.internal(owner, context.principal.scopes))
                    if action == "cancel":
                        if self._active == ident:
                            self._stop.set()
                        row = self._latch_stage_stop(ident, owner)
                        if self._active != ident and row.document['state'] != 'completed':
                            request = row.document['receipts'].get('speech_request')
                            if request and self._child_status(row):
                                self.speech.cancel(context, request['batch_id'])
                            operation_id = self._render_ids(row)[-1]
                            try:
                                rendered = self.render.operation(operation_id, owner)
                            except KeyError:
                                rendered = None
                            if (rendered and self._owns_render(row, operation_id)
                                    and rendered['state'] not in {'completed', 'failed', 'cancelled', 'indeterminate'}):
                                self.render.cancel(operation_id, owner)
                            row = self._cleanup(row, context)
                            self._save(row, state='paused', failure='Stopped. Saved results remain available.')
                    elif action == "resume":
                        if type(payload.get('retry_failed', False)) is not bool:
                            raise ValueError('retry_failed must be a boolean')
                        if row.document["state"] != "completed" or self.stage_delivery is not None:
                            self._admission()
                            if self.stage_delivery is not None:
                                # A fresh owner task may recover even a completed
                                # checkpoint's notice. Children are never relaunched;
                                # background retries and restarts cannot renew it.
                                intent = self.stage_delivery.resume_enrollment(context, thaw_json_value(row.document))
                                if row.document["state"] == "completed" and intent is None:
                                    raise PermissionError('Completed notice recovery needs a fresh Full auto owner task')
                                if intent != thaw_json_value(row.document.get("stage_delivery")) or row.document.get("stage_auto_stopped"):
                                    row = self._save(row, stage_delivery=intent, stage_auto_stopped=False)
                            if row.document["state"] != "completed":
                                self._launch(row, context, retry_failed=payload.get('retry_failed', False))
                            else:
                                self.stage_delivery.workflow.delivery.wake()
                    elif action == "approve":
                        self._admission()
                        if payload.get("expected_review_token") != row.document["review_token"]:
                            raise ValueError("Review the current production before approving")
                        if row.document["state"] == "completed" and row.document.get("approved_review"):
                            raise ValueError("Production is already approved and completed; read status for its saved output instead of approving again")
                        if row.document["state"] != "awaiting_review":
                            raise ValueError("Review the current production before approving")
                        current = self.authority.load(row.document["project"])
                        if current["change_token"] != row.document["review"]["change_token"]:
                            raise ValueError("Project changed since review; resume to refresh the review")
                        timing = _narration_timing_warnings(current['project'], row.document['prepared'])
                        if timing:
                            raise ValueError('Fix narration timing before approval: ' + ' '.join(timing))
                        notes = payload.get("notes", "")
                        if not isinstance(notes, str) or len(notes) > 2000:
                            raise ValueError("Review notes exceed their limit")
                        changes = {"approved_review": {**thaw_json_value(row.document["review"]), "approved_by": actor, "notes": notes}}
                        if self.stage_delivery is not None:
                            # Fresh approval is also a continuation: use the same
                            # owned finite enrollment checks as resume, after all
                            # current-review validation and before launch.
                            intent = self.stage_delivery.resume_enrollment(context, thaw_json_value(row.document))
                            if intent != thaw_json_value(row.document.get("stage_delivery")) or row.document.get("stage_auto_stopped"):
                                changes.update(stage_delivery=intent, stage_auto_stopped=False)
                        row = self._save(row, **changes)
                        self._launch(row, context)
                    elif action == "forget":
                        if self._active == ident or payload.get("confirmation") != "forget:"+ident:
                            raise ValueError("Stop the production before forgetting it, with exact confirmation")
                        row = self._cleanup(row, context)
                        if 'setup_request' in row.document['receipts'] and 'setup' not in row.document['receipts']:
                            raise ValueError('Recover the uncertain worker setup before forgetting this record')
                        request = row.document['receipts'].get('speech_request')
                        if request and self._child_status(row):
                            self.speech.forget(context, request['batch_id'], 'forget:'+request['batch_id'])
                        for operation_id in self._render_ids(row):
                            try:
                                rendered = self.render.operation(operation_id, owner)
                            except KeyError:
                                rendered = None
                            if rendered and rendered['state'] not in {'completed', 'failed', 'cancelled'}:
                                raise ValueError('Stop or recover the original render before forgetting its production')
                        for media in row.document['prepared']['document']['media_bin']:
                            artifact_id = media['artifact_id']
                            self.authority.artifacts.remove_reference('production:'+fingerprint([ident, artifact_id])[:48], expected_artifact_id=artifact_id)
                        self.store.delete(row.document_id, expected_revision=row.revision, command_id=row.document_id+":forget",
                            confirmation=f"delete:{row.document_id}:{row.revision}")
                        return {"production_id": ident, "forgotten": True, "media_deleted": False, "project_deleted": False}
                if action == 'status' and wait_seconds:
                    self.wait_for_checkpoint(context, ident, wait_seconds)
                    # An explicitly delegated human read may have been revoked
                    # during the wait. Recheck before returning its saved data.
                    with self._lock:
                        row = self.store.load('production:'+ident)
                        if not allowed(context, row):
                            raise ApplicationServiceError('production.not_found', 'Production was not found', status=404)
                if action == 'status' and self.stage_delivery is not None:
                    with self._lock:
                        row = self._load(ident, owner)
                        result = self.summary(ident, owner) if summary else self.status(ident, owner)
                        delivery = self.stage_delivery.delivery_status(row)
                        if not allowed(context, row):
                            raise ApplicationServiceError('production.not_found', 'Production was not found', status=404)
                        if delivery is not None:
                            result = {**result, 'automatic_continuation': {**result['automatic_continuation'], 'delivery': delivery}}
                        follow_up = self.stage_delivery.wait_evidence(context, row)
                        if follow_up is not None and result['active'] and result['state'] in {'pending', 'running'}:
                            result = {**result, 'follow_up': follow_up}
                        elif (delivery is not None and delivery['state'] in {'blocked', 'indeterminate'}
                                and context.principal.principal_id == owner):
                            result = {**result, 'follow_up': dict(action='report_state', production_id=ident,
                                root_id=delivery['root_id'], occurrence_id=delivery['occurrence_id'],
                                state=delivery['state'], reason=delivery['reason'])}
                else:
                    result = self.summary(ident, owner) if summary else self.status(ident, owner)
                return result
            except KeyError as exc:
                raise ApplicationServiceError("production.not_found", "Production or required field was not found", status=404) from exc
            except (TypeError, ValueError) as exc:
                raise ApplicationServiceError("production.invalid_request", str(exc)) from exc

        return ApplicationServiceBinding("vme.production", handle, status)

    def shutdown(self, timeout_seconds=20):
        with self._lock:
            self._accepting = False
            self._stop.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout_seconds)
        if thread is not None and thread.is_alive():
            raise RuntimeError("Production dispatcher has not stopped")
        # CLI26: a damaged or malformed row is noted and counted as needing cleanup (fail-closed).
        pending = 0
        for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=100):
            row = checked.snapshot
            state = row.document.get('state') if row is not None and isinstance(row.document, Mapping) else None
            if not _nonempty_text(state):
                _note_unreadable(checked, "A saved production record could not be read at shutdown; it was left "
                                 "as saved and counted as needing cleanup.")
                pending += 1
            elif state == 'cleanup_required':
                pending += 1
        return {"clean": True, "worker_alive": False, "cleanup_required_count": pending}


@dataclass
class CreatorProductionShutdownParticipant:
    runtime: CreatorProductionRuntime
    participant_id: str = "resource-creator-production"

    def stop(self):
        return self.runtime.shutdown()
