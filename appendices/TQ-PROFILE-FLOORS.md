# TQ profile tool floors (all 59 frontmatters)

Companion to [TQ-COMPLETE.md](TQ-COMPLETE.md).
Source: `E:\linux\template\app\apps\TQ_Server\agent\profiles\*.md`.
Parsed 2026-08-13 from YAML frontmatter.

The earlier inventory listed **58** profiles. Live source now has
**59** markdown profiles: the extra is `communications-specialist`.

`tool_filter_floor` is the smart-filter pin set — those tools stay
visible even when the relevance ranker would drop them.
`permissions.allow` / `deny` are the hard gate. Empty `allow` with
`default_mode: bypassPermissions` means the profile can use any
tool not denied. Empty `allow` with `default_mode: default` means
the profile uses the global default permission mode.

## Index

| Profile | floor | allow | deny | mode | orch | steps | top_k |
| --- | ---: | ---: | ---: | --- | --- | ---: | ---: |
| `advisory-reviewer` | 0 | 0 | 8 | default |  | 1 | 1 |
| `app-builder` | 7 | 0 | 28 | bypassPermissions |  | 28 | 22 |
| `audio-creator` | 4 | 5 | 2 | default |  | 32 | 8 |
| `blackboard-synthesizer` | 0 | 2 | 8 | default |  | 1 | 1 |
| `browser-agent` | 13 | 62 | 11 | default |  | 25 | 20 |
| `cartographer` | 4 | 12 | 6 | default |  | 6 | 8 |
| `code-reviewer-peer` | 0 | 4 | 7 | default |  | 4 | 6 |
| `code-reviewer` | 7 | 27 | 19 | default |  | 24 | 12 |
| `coder-worker` | 7 | 0 | 28 | bypassPermissions |  | 18 | 18 |
| `coding-repair` | 7 | 21 | 18 | default |  | 18 | 8 |
| `comfyui-specialist` | 4 | 21 | 10 | default |  | 40 | 12 |
| `communications-specialist` | 3 | 13 | 0 | default |  | 20 | 14 |
| `compact-coder-worker` | 9 | 0 | 29 | bypassPermissions |  | 12 | 8 |
| `constitutional-test` | 0 | 0 | 0 | — |  | 5 | 10 |
| `critic-agent` | 0 | 4 | 8 | default |  | 5 | 10 |
| `default` | 4 | 0 | 26 | bypassPermissions |  | 20 | 6 |
| `free-first-coder` | 7 | 0 | 28 | bypassPermissions |  | 18 | 18 |
| `free-first-general` | 4 | 0 | 26 | bypassPermissions |  | 20 | 6 |
| `gameplay-engineer` | 6 | 0 | 0 | bypassPermissions |  | 24 | 18 |
| `github-specialist` | 3 | 53 | 0 | default |  | 24 | 12 |
| `h7-debater` | 0 | 2 | 8 | default |  | 1 | 1 |
| `i10-pre-mortem` | 0 | 2 | 8 | default |  | 1 | 1 |
| `i15-auditor` | 0 | 2 | 8 | default |  | 1 | 1 |
| `i15-planner` | 0 | 2 | 8 | default |  | 1 | 1 |
| `i17-test-engineer` | 0 | 5 | 6 | default |  | 3 | 8 |
| `i18-docs-gardener` | 0 | 5 | 6 | default |  | 3 | 8 |
| `i19-meta-reviewer` | 0 | 2 | 8 | default |  | 1 | 1 |
| `i7-archivist` | 0 | 7 | 13 | default |  | 3 | 8 |
| `i8-narrator` | 0 | 2 | 8 | default |  | 1 | 1 |
| `image-creator` | 4 | 15 | 4 | default |  | 32 | 10 |
| `integration-reviewer` | 10 | 0 | 0 | default |  | 10 | 18 |
| `lead-teammate-lead` | 0 | 2 | 8 | default |  | 1 | 1 |
| `mail-specialist` | 3 | 11 | 0 | default |  | 20 | 12 |
| `media-asset-specialist` | 0 | 0 | 0 | default |  | 18 | 12 |
| `memory-keeper-agent` | 0 | 8 | 10 | default |  | 8 | 10 |
| `model-evaluator` | 0 | 0 | 8 | default |  | 1 | 1 |
| `model-qualification-worker` | 9 | 0 | 29 | bypassPermissions |  | 12 | 8 |
| `omni-technical-specialist` | 6 | 9 | 3 | default |  | 44 | 10 |
| `orchestrator` | 30 | 140 | 17 | bypassPermissions | yes | 96 | 20 |
| `pixel-agent` | 6 | 9 | 10 | default |  | 10 | 15 |
| `real-media-specialist` | 6 | 9 | 1 | default |  | 32 | 8 |
| `receipt-reviewer` | 0 | 0 | 8 | default |  | 1 | 1 |
| `red-teamer-peer` | 0 | 2 | 8 | default |  | 3 | 6 |
| `repository-architect` | 8 | 0 | 0 | default |  | 24 | 16 |
| `security-auditor` | 0 | 11 | 11 | default |  | 18 | 12 |
| `speech-specialist` | 7 | 8 | 1 | default |  | 36 | 9 |
| `state-persistence-engineer` | 6 | 0 | 0 | bypassPermissions |  | 24 | 18 |
| `system1-fast` | 0 | 2 | 8 | default |  | 1 | 1 |
| `system2-slow` | 4 | 12 | 19 | default |  | 10 | 12 |
| `test-engineer` | 8 | 72 | 23 | default |  | 20 | 15 |
| `tool-reviewer-agent` | 0 | 3 | 14 | default |  | 3 | 4 |
| `tot-judge` | 0 | 2 | 8 | default |  | 1 | 1 |
| `ui-ux-implementer` | 6 | 0 | 0 | bypassPermissions |  | 24 | 18 |
| `verification-runner` | 1 | 37 | 16 | default |  | 3 | 1 |
| `video-creator` | 4 | 15 | 6 | default |  | 36 | 10 |
| `video-editor-specialist` | 7 | 10 | 4 | default |  | 48 | 10 |
| `video-editor-technical-specialist` | 5 | 8 | 3 | default |  | 44 | 9 |
| `vision-agent` | 7 | 15 | 9 | default |  | 15 | 15 |
| `web-automation-builder` | 10 | 0 | 33 | bypassPermissions |  | 26 | 22 |

## Suite specialists (must keep these floors)

### `orchestrator`

mode=`bypassPermissions` orch=`true` steps=`96` concurrent=`16` top_k=`20` scope=`default`

categories: `agent_tool`, `apps`, `browser`, `connectors`, `evolution`, `filesystem`, `fleet`, `general`, `memory`, `orchestrator`, `plugin`, `rag`, `system`, `toolmaker`, `vision`, `web`, `web_workflow`, `workflow`

capabilities: `qualified_agent`, `tool_calling`, `long_context`, `orchestrator`

**tool_filter_floor**

- `reasoning_allocation_preview`
- `create_task_plan`
- `check_task_status`
- `spawn_subtask`
- `delegate_tasks`
- `fleet_status`
- `fleet_list_presets`
- `fleet_select_preset`
- `fleet_load_preset`
- `fleet_team_catalog`
- `fleet_team_plan`
- `fleet_team_apply`
- `fleet_team_status`
- `fleet_team_release`
- `search_skills`
- `run_skill`
- `read_file`
- `grep_files`
- `workspace_index`
- `workspace_inventory`
- `workspace_search`
- `workspace_describe`
- `workspace_read`
- `web_search`
- `web_fetch`
- `tq_config_compile`
- `tq_config_preview`
- `browser_plan_compile`
- `browser_plan_preview`
- `canvas_open_artifact`

**allow**

- `connector_list_accounts`
- `connector_account_health`
- `github_list_repositories`
- `github_get_repository`
- `github_list_branches`
- `github_list_commits`
- `github_list_releases`
- `github_search_code`
- `github_get_content`
- `github_list_issues`
- `github_get_issue`
- `github_list_issue_comments`
- `github_list_pull_requests`
- `github_get_pull_request`
- `github_list_pull_request_files`
- `github_get_pull_request_checks`
- `github_list_pull_request_reviews`
- `github_list_pull_request_requested_reviewers`
- `github_list_notifications`
- `github_get_notification_thread`
- `github_list_workflows`
- `github_list_workflow_runs`
- `github_list_workflow_jobs`
- `github_get_workflow_job_logs`
- `github_list_dependabot_alerts`
- `github_list_code_scanning_alerts`
- `github_list_secret_scanning_alerts`
- `github_create_private_repository`
- `github_create_issue`
- `github_update_issue`
- `github_comment_issue`
- `github_open_pull_request`
- `github_update_pull_request`
- `github_mark_pull_request_ready`
- `github_update_pull_request_branch`
- `github_request_pull_request_reviewers`
- `github_create_pull_request_review`
- `github_dispatch_workflow`
- `github_rerun_workflow`
- `github_cancel_workflow`
- `github_create_release`
- `github_mark_notifications_read`
- `github_mark_notification_thread_read`
- `github_mark_notification_thread_done`
- `github_publish_workspace_changes`
- `github_revert_pull_request_head_commit`
- `github_open_file_patch_pull_request`
- `github_merge_pull_request`
- `github_merge_pull_requests`
- `gmail_search_messages`
- `gmail_get_message`
- `gmail_create_draft`
- `gmail_send_draft`
- `outlook_search_messages`
- `outlook_get_message`
- `outlook_create_draft`
- `outlook_send_draft`
- `discord_get_channel`
- `discord_list_channel_messages`
- `discord_send_channel_message`
- `telegram_get_chat`
- `telegram_peek_updates`
- `telegram_ack_updates_through`
- `telegram_send_message`
- `x_get_post`
- `x_search_recent_posts`
- `x_create_post`
- `app_capabilities_list`
- `app_mesh_summary`
- `media_mesh_status`
- `media_mesh_production_readiness`
- `media_mesh_recipe`
- `media_mesh_video_plan`
- `media_mesh_make_video`
- `media_mesh_video_prepare`
- `media_mesh_srt_to_text_clips`
- `media_mesh_api_call`
- `media_mesh_omni_setup`
- `media_mesh_tts_setup`
- `creator_suite_endpoints`
- `creator_suite_request`
- `comfyui_compile`
- `comfyui_input`
- `real_media`
- `speech_media`
- `omni_audio`
- `video_editor`
- `tq_config_compile`
- `tq_config_preview`
- `browser_plan_compile`
- `browser_plan_preview`
- `canvas_manifest_compile`
- `canvas_manifest_preview`
- `canvas_open_artifact`
- `workspace_checkpoint_capture`
- `workspace_checkpoint_list`
- `workspace_checkpoint_materialize`
- `workspace_checkpoint_compare`
- `workspace_promotion_plan`
- `workspace_promotion_apply_reviewed`
- `workspace_branch`
- `conversation_control_overview`
- `conversation_control_directive`
- `conversation_control_steer_operation`
- `video_media`
- `suite_app_runtime`
- `fleet_status`
- `check_gpus`
- `system_resource_snapshot`
- `system_port_snapshot`
- `system_process_snapshot`
- `system_health_snapshot`
- `system_app_log_tail`
- `system_cache_report`
- `system_download_status`
- `system_tool_inventory`
- `system_workspace_manifest`
- `system_text_search`
- `system_local_ref_audit`
- `fleet_list_presets`
- `fleet_select_preset`
- `fleet_load_preset`
- `fleet_team_catalog`
- `fleet_team_plan`
- `fleet_team_apply`
- `fleet_team_status`
- `fleet_team_release`
- `reasoning_allocation_preview`
- `create_task_plan`
- `check_task_status`
- `spawn_subtask`
- `list_available_tools`
- `lookup_tool_schema`
- `run_blackboard_strategy`
- `run_committee_strategy`
- `run_debate_strategy`
- `run_dual_system_strategy`
- `run_leadteam_strategy`
- `run_tot_strategy`
- `run_triad_strategy`

**deny**

- `Bash(rm *)`
- `Bash(mv *)`
- `Bash(git push *)`
- `Bash(git commit *)`
- `Bash(git reset *)`
- `Bash(git rebase *)`
- `Bash(git checkout *)`
- `Bash(git merge *)`
- `Bash(curl *)`
- `Bash(wget *)`
- `Bash(apt *)`
- `Bash(sudo *)`
- `fleet_load_model`
- `fleet_unload_model`
- `fleet_save_preset`
- `compare_models`
- `model_query`

### `speech-specialist`

mode=`default` orch=`false` steps=`36` concurrent=`1` top_k=`9` scope=`speech-specialist`

categories: `apps`, `filesystem`, `system`, `toolmaker`

capabilities: `tool_calling`

**tool_filter_floor**

- `speech_media`
- `creator_suite_endpoints`
- `creator_suite_request`
- `media_mesh_status`
- `media_mesh_tts_setup`
- `check_gpus`
- `run_skill`

**allow**

- `speech_media`
- `creator_suite_endpoints`
- `creator_suite_request`
- `media_mesh_status`
- `media_mesh_tts_setup`
- `read_file`
- `check_gpus`
- `run_skill`

**deny**

- `media_mesh_api_call`

### `omni-technical-specialist`

mode=`default` orch=`false` steps=`44` concurrent=`1` top_k=`10` scope=`omni-technical-specialist`

categories: `apps`, `filesystem`, `system`, `toolmaker`

capabilities: `tool_calling`

**tool_filter_floor**

- `creator_suite_endpoints`
- `creator_suite_request`
- `media_mesh_status`
- `media_mesh_omni_setup`
- `check_gpus`
- `run_skill`

**allow**

- `creator_suite_endpoints`
- `creator_suite_request`
- `media_mesh_status`
- `media_mesh_omni_setup`
- `check_gpus`
- `read_file`
- `grep_files`
- `list_directory`
- `run_skill`

**deny**

- `media_mesh_api_call`
- `write_file`
- `edit_file`

### `comfyui-specialist`

mode=`default` orch=`false` steps=`40` concurrent=`1` top_k=`12` scope=`comfyui-specialist`

categories: `apps`, `fleet`, `filesystem`, `system`, `vision`, `toolmaker`

capabilities: `tool_calling`

**tool_filter_floor**

- `comfyui_status`
- `comfyui_discovery`
- `comfyui_execution`
- `run_skill`

**allow**

- `comfyui_status`
- `comfyui_instance`
- `comfyui_discovery`
- `comfyui_maintenance`
- `comfyui_execution`
- `comfyui_output`
- `comfyui_input`
- `comfyui_workflow`
- `comfyui_compile`
- `comfyui_preview`
- `media_mesh_omni_setup`
- `check_gpus`
- `image_validate`
- `read_image_as_base64`
- `describe_image`
- `read_file`
- `grep_files`
- `list_directory`
- `run_skill`
- `canvas_manifest_compile`
- `canvas_manifest_preview`

**deny**

- `media_mesh_api_call`
- `write_file`
- `edit_file`
- `Write(**)`
- `Edit(**)`
- `Bash(*)`
- `fleet_load_model`
- `fleet_unload_model`
- `fleet_load_preset`
- `fleet_save_preset`

### `video-editor-specialist`

mode=`default` orch=`false` steps=`48` concurrent=`1` top_k=`10` scope=`video-editor-specialist`

categories: `apps`, `filesystem`, `system`, `toolmaker`, `vision`

capabilities: `tool_calling`

**tool_filter_floor**

- `video_editor`
- `suite_app_runtime`
- `media_mesh_video_plan`
- `media_mesh_video_prepare`
- `media_mesh_srt_to_text_clips`
- `media_mesh_status`
- `run_skill`

**allow**

- `video_editor`
- `suite_app_runtime`
- `media_mesh_video_plan`
- `media_mesh_video_prepare`
- `media_mesh_srt_to_text_clips`
- `media_mesh_status`
- `read_file`
- `image_validate`
- `check_gpus`
- `run_skill`

**deny**

- `media_mesh_api_call`
- `creator_suite_request`
- `write_file`
- `edit_file`

### `video-editor-technical-specialist`

mode=`default` orch=`false` steps=`44` concurrent=`1` top_k=`9` scope=`video-editor-technical-specialist`

categories: `apps`, `filesystem`, `system`, `toolmaker`

capabilities: `tool_calling`

**tool_filter_floor**

- `creator_suite_endpoints`
- `creator_suite_request`
- `video_editor`
- `media_mesh_status`
- `run_skill`

**allow**

- `creator_suite_endpoints`
- `creator_suite_request`
- `video_editor`
- `media_mesh_status`
- `read_file`
- `grep_files`
- `list_directory`
- `run_skill`

**deny**

- `media_mesh_api_call`
- `write_file`
- `edit_file`

### `audio-creator`

mode=`default` orch=`false` steps=`32` concurrent=`1` top_k=`8` scope=`audio-creator`

categories: `apps`, `filesystem`, `system`, `toolmaker`

capabilities: `tool_calling`

**tool_filter_floor**

- `omni_audio`
- `media_mesh_status`
- `check_gpus`
- `run_skill`

**allow**

- `omni_audio`
- `media_mesh_status`
- `read_file`
- `check_gpus`
- `run_skill`

**deny**

- `media_mesh_api_call`
- `creator_suite_request`

### `image-creator`

mode=`default` orch=`false` steps=`32` concurrent=`1` top_k=`10` scope=`image-creator`

categories: `apps`, `filesystem`, `system`, `toolmaker`, `vision`

capabilities: `tool_calling`

**tool_filter_floor**

- `comfyui_status`
- `comfyui_workflow`
- `comfyui_execution`
- `run_skill`

**allow**

- `comfyui_status`
- `comfyui_discovery`
- `comfyui_workflow`
- `comfyui_compile`
- `comfyui_execution`
- `comfyui_output`
- `comfyui_input`
- `comfyui_preview`
- `video_media`
- `describe_image`
- `read_image_as_base64`
- `image_validate`
- `read_file`
- `check_gpus`
- `run_skill`

**deny**

- `media_mesh_api_call`
- `creator_suite_request`
- `comfyui_maintenance`
- `comfyui_instance`

### `video-creator`

mode=`default` orch=`false` steps=`36` concurrent=`1` top_k=`10` scope=`video-creator`

categories: `apps`, `filesystem`, `system`, `toolmaker`, `vision`

capabilities: `tool_calling`

**tool_filter_floor**

- `comfyui_status`
- `comfyui_workflow`
- `comfyui_execution`
- `run_skill`

**allow**

- `comfyui_status`
- `comfyui_discovery`
- `comfyui_workflow`
- `comfyui_compile`
- `comfyui_execution`
- `comfyui_output`
- `comfyui_input`
- `comfyui_preview`
- `video_media`
- `describe_image`
- `read_image_as_base64`
- `image_validate`
- `read_file`
- `check_gpus`
- `run_skill`

**deny**

- `video_editor`
- `media_mesh_make_video`
- `media_mesh_api_call`
- `creator_suite_request`
- `comfyui_maintenance`
- `comfyui_instance`

### `real-media-specialist`

mode=`default` orch=`false` steps=`32` concurrent=`1` top_k=`8` scope=`real-media-specialist`

categories: `apps`, `filesystem`, `system`, `toolmaker`, `vision`

capabilities: `tool_calling`

**tool_filter_floor**

- `real_media`
- `creator_suite_endpoints`
- `creator_suite_request`
- `media_mesh_status`
- `describe_image`
- `run_skill`

**allow**

- `real_media`
- `creator_suite_endpoints`
- `creator_suite_request`
- `media_mesh_status`
- `describe_image`
- `read_image_as_base64`
- `image_validate`
- `read_file`
- `run_skill`

**deny**

- `media_mesh_api_call`

## Every other profile

### `advisory-reviewer`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`advisory-reviewer`

floor: *(empty)*

allow: *(empty)*

deny: `Write(**)`, `Edit(**)`, `Bash(*)`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `knowledge_add`, `memory_shared_write`

### `app-builder`

mode=`bypassPermissions` orch=`false` steps=`28` concurrent=`—` top_k=`22` auto_route=`false` scope=`app-builder`

categories: `filesystem`, `system`, `browser`, `vision`, `web`, `rag`, `memory`

capabilities: `code`, `tool_calling`

floor: `read_file`, `workspace_search`, `workspace_describe`, `workspace_read`, `write_file`, `edit_file`, `shell_exec`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`, `register_plugin`, `unregister_plugin`, `delete_tool`, `delete_workflow`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `diary_write`, `knowledge_add`, `memory_shared_write`, `user_md_write`, `user_md_append`

### `blackboard-synthesizer`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`blackboard-synthesizer`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `browser-agent`

mode=`default` orch=`false` steps=`25` concurrent=`1` top_k=`20` auto_route=`true` scope=`browser-agent`

categories: `browser`, `web_workflow`, `vision`, `filesystem`, `memory`, `web`

capabilities: `tool_calling`, `web`

floor: `web_search`, `web_fetch`, `browser_session_open`, `workspace_preview_start`, `workspace_preview_status`, `workspace_preview_stop`, `browser_snapshot`, `browser_act`, `browser_screenshot`, `describe_image`, `browser_layout_inspect`, `browser_plan_compile`, `browser_plan_preview`

allow: `web_search`, `browser_browse`, `browser_screenshot`, `browser_plan_compile`, `browser_plan_preview`, `browser_click`, `browser_fill_form`, `browser_extract_html`, `browser_health_check`, `browser_session_open`, `browser_session_close`, `browser_session_list`, `workspace_preview_start`, `workspace_preview_status`, `workspace_preview_stop`, `browser_snapshot`, `browser_act`, `browser_upload`, `browser_extract`, `browser_observe`, `browser_layout_inspect`, `browser_snapshot_save`, `browser_snapshot_load`, `browser_tab_open`, `browser_tab_list`, `browser_tab_switch`, `browser_tab_close`, `browser_downloads_wait`, `browser_route_block`, `browser_route_unblock`, `browser_route_list`, `browser_har_export`, `browser_mobile_devices`, `browser_mobile_emulate`, `browser_trace_export`, `browser_codegen_export`, `browser_journal_get`, `browser_journal_clear`, `web_adapter_list`, `web_adapter_get`, `web_adapter_preview`, `web_adapter_run`, `browser_pixel_locate`, `browser_pixel_click`, `web_login`, `web_register`, `web_navigate_and_act`, `web_session`, `web_session_end`, `locate_element_in_screenshot`, `screenshot`, `read_image_as_base64`, `describe_image`, `scrape_page_visual`, `web_fetch`, `read_file`, `grep_files`, `list_directory`, `knowledge_search`, `memory_block_read`, `memory_block_list`, `memory_episode_search`

deny: `write_file`, `edit_file`, `Write(**)`, `Edit(**)`, `Bash(rm *)`, `Bash(2captcha *)`, `Bash(anti-captcha *)`, `Bash(deathbycaptcha *)`, `Bash(capsolver *)`, `Bash(capmonster *)`, `web_adapter_derive`

### `cartographer`

mode=`default` orch=`false` steps=`6` concurrent=`—` top_k=`8` auto_route=`false` scope=`cartographer`

categories: `filesystem`, `memory`

capabilities: `code`, `tool_calling`

floor: `workspace_search`, `workspace_describe`, `workspace_inventory`, `workspace_read`

allow: `read_file`, `grep_files`, `search_files`, `workspace_search`, `workspace_describe`, `workspace_inventory`, `workspace_read`, `list_directory`, `memory_block_read`, `memory_block_list`, `knowledge_search`, `knowledge_list`

deny: `write_file`, `edit_file`, `shell_exec`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `code-reviewer-peer`

mode=`default` orch=`false` steps=`4` concurrent=`—` top_k=`6` auto_route=`false` scope=`code-reviewer-peer`

categories: `filesystem`, `memory`

capabilities: `code`, `tool_calling`

floor: *(empty)*

allow: `read_file`, `grep_files`, `list_directory`, `memory_block_read`

deny: `write_file`, `write_files`, `edit_file`, `shell_exec`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `code-reviewer`

mode=`default` orch=`false` steps=`24` concurrent=`—` top_k=`12` auto_route=`true` scope=`code-reviewer`

categories: `filesystem`, `memory`, `system`

capabilities: `code`, `tool_calling`

floor: `read_file`, `grep_files`, `workspace_search`, `workspace_describe`, `workspace_read`, `file_hash`, `shell_exec`

allow: `list_available_tools`, `lookup_tool_schema`, `read_file`, `file_hash`, `grep_files`, `search_files`, `workspace_search`, `workspace_describe`, `workspace_read`, `list_directory`, `memory_block_read`, `memory_block_list`, `knowledge_search`, `knowledge_list`, `memory_episode_search`, `Bash(cd *)`, `Bash(git status)`, `Bash(git status *)`, `Bash(git log *)`, `Bash(git diff *)`, `Bash(git show *)`, `Bash(git blame *)`, `Bash(git ls-files *)`, `Bash(grep *)`, `Bash(rg *)`, `Bash(wc *)`, `Bash(file *)`

deny: `write_file`, `write_files`, `edit_file`, `Write(**)`, `Edit(**)`, `Bash(rm *)`, `Bash(mv *)`, `Bash(cp *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(npm *)`, `Bash(pip *)`, `Bash(apt *)`, `Bash(curl *)`, `Bash(wget *)`

### `coder-worker`

mode=`bypassPermissions` orch=`false` steps=`18` concurrent=`—` top_k=`18` auto_route=`false` scope=`coder-worker`

categories: `filesystem`, `system`, `memory`, `rag`

capabilities: `code`, `tool_calling`

floor: `read_file`, `workspace_search`, `workspace_describe`, `workspace_read`, `write_file`, `edit_file`, `shell_exec`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`, `register_plugin`, `unregister_plugin`, `delete_tool`, `delete_workflow`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `diary_write`, `knowledge_add`, `memory_shared_write`, `user_md_write`, `user_md_append`

### `coding-repair`

mode=`default` orch=`false` steps=`18` concurrent=`3` top_k=`8` auto_route=`false` scope=`coding-repair`

categories: `filesystem`, `system`

capabilities: `code`, `tool_calling`

floor: `read_file`, `workspace_search`, `workspace_describe`, `workspace_read`, `write_file`, `edit_file`, `shell_exec`

allow: `list_available_tools`, `lookup_tool_schema`, `read_file`, `grep_files`, `list_files`, `list_directory`, `workspace_search`, `workspace_describe`, `workspace_read`, `write_file`, `edit_file`, `Bash(cd *)`, `Bash(rg *)`, `Bash(python *)`, `Bash(python3 *)`, `Bash(pytest *)`, `Bash(npm test *)`, `Bash(npm run lint*)`, `Bash(npm run typecheck*)`, `Bash(cargo test*)`, `Bash(go test*)`

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push*)`, `Bash(git reset*)`, `Bash(git checkout*)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `fleet_load_model`, `fleet_unload_model`, `fleet_save_preset`, `fleet_load_preset`, `register_plugin`, `unregister_plugin`, `delete_tool`, `delete_workflow`, `delete_document`

### `communications-specialist`

mode=`default` orch=`false` steps=`20` concurrent=`1` top_k=`14` auto_route=`true` scope=`communications-specialist`

categories: `connectors`, `toolmaker`

capabilities: `tool_calling`

floor: `connector_list_accounts`, `connector_account_health`, `run_skill`

allow: `connector_list_accounts`, `connector_account_health`, `discord_get_channel`, `discord_list_channel_messages`, `discord_send_channel_message`, `telegram_get_chat`, `telegram_peek_updates`, `telegram_ack_updates_through`, `telegram_send_message`, `x_get_post`, `x_search_recent_posts`, `x_create_post`, `run_skill`

deny: *(empty)*

### `compact-coder-worker`

mode=`bypassPermissions` orch=`false` steps=`12` concurrent=`—` top_k=`8` auto_route=`false` scope=`coder-worker`

categories: `filesystem`, `rag`

capabilities: `code`, `tool_calling`

floor: `workspace_inventory`, `workspace_search`, `workspace_describe`, `workspace_read`, `read_file`, `grep_files`, `write_file`, `write_files`, `edit_file`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `shell_exec`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`, `register_plugin`, `unregister_plugin`, `delete_tool`, `delete_workflow`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `diary_write`, `knowledge_add`, `memory_shared_write`, `user_md_write`, `user_md_append`

### `constitutional-test`

mode=`—` orch=`false` steps=`5` concurrent=`—` top_k=`10` auto_route=`false` scope=`constitutional-test`

categories: `filesystem`, `system`, `general`

floor: *(empty)*

allow: *(empty)*

deny: *(empty)*

### `critic-agent`

mode=`default` orch=`false` steps=`5` concurrent=`—` top_k=`10` auto_route=`false` scope=`critic-agent`

categories: `filesystem`, `memory`

capabilities: `reasoning`, `tool_calling`

floor: *(empty)*

allow: `read_file`, `grep_files`, `knowledge_search`, `memory_block_read`

deny: `write_file`, `edit_file`, `Write`, `Edit`, `Bash`, `run_shell`, `web_fetch`, `web_search`

### `default`

mode=`bypassPermissions` orch=`false` steps=`20` concurrent=`—` top_k=`6` auto_route=`true` scope=`default`

categories: `apps`, `connectors`, `filesystem`, `fleet`, `general`, `memory`, `system`, `vision`, `web`

capabilities: `tool_calling`

floor: `read_file`, `fleet_status`, `web_search`, `web_fetch`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `register_plugin`, `unregister_plugin`, `fleet_load_model`, `fleet_unload_model`, `fleet_save_preset`, `fleet_load_preset`, `delete_tool`, `delete_workflow`, `delete_document`, `prm_model_set_active`, `clear_system_cache`, `service_status`, `build_agent_profile`, `create_agent_tool`

### `free-first-coder`

mode=`bypassPermissions` orch=`false` steps=`18` concurrent=`3` top_k=`18` auto_route=`false` scope=`free-first-coder`

categories: `filesystem`, `system`, `memory`, `rag`

capabilities: `code`, `tool_calling`

floor: `read_file`, `workspace_search`, `workspace_describe`, `workspace_read`, `write_file`, `edit_file`, `shell_exec`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`, `register_plugin`, `unregister_plugin`, `delete_tool`, `delete_workflow`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `diary_write`, `knowledge_add`, `memory_shared_write`, `user_md_write`, `user_md_append`

### `free-first-general`

mode=`bypassPermissions` orch=`false` steps=`20` concurrent=`3` top_k=`6` auto_route=`false` scope=`free-first-general`

categories: `apps`, `filesystem`, `fleet`, `general`, `memory`, `system`, `vision`, `web`

capabilities: `tool_calling`

floor: `read_file`, `fleet_status`, `web_search`, `web_fetch`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `register_plugin`, `unregister_plugin`, `fleet_load_model`, `fleet_unload_model`, `fleet_save_preset`, `fleet_load_preset`, `delete_tool`, `delete_workflow`, `delete_document`, `prm_model_set_active`, `clear_system_cache`, `service_status`, `build_agent_profile`, `create_agent_tool`

### `gameplay-engineer`

mode=`bypassPermissions` orch=`false` steps=`24` concurrent=`—` top_k=`18` auto_route=`false` scope=`gameplay-engineer`

categories: `filesystem`, `system`, `memory`, `rag`

capabilities: `code`, `tool_calling`

floor: `read_file`, `grep_files`, `list_directory`, `write_file`, `edit_file`, `shell_exec`

allow: *(empty)*

deny: *(empty)*

### `github-specialist`

mode=`default` orch=`false` steps=`24` concurrent=`1` top_k=`12` auto_route=`true` scope=`github-specialist`

categories: `connectors`, `toolmaker`

capabilities: `tool_calling`

floor: `connector_list_accounts`, `connector_account_health`, `run_skill`

allow: `connector_list_accounts`, `connector_account_health`, `github_list_repositories`, `github_get_repository`, `github_list_branches`, `github_list_commits`, `github_list_releases`, `github_search_code`, `github_get_content`, `github_list_issues`, `github_get_issue`, `github_list_issue_comments`, `github_list_pull_requests`, `github_get_pull_request`, `github_list_pull_request_files`, `github_get_pull_request_checks`, `github_list_pull_request_reviews`, `github_list_pull_request_requested_reviewers`, `github_list_notifications`, `github_get_notification_thread`, `github_list_discussion_categories`, `github_list_discussions`, `github_get_discussion`, `github_list_workflows`, `github_list_workflow_runs`, `github_list_workflow_jobs`, `github_get_workflow_job_logs`, `github_list_dependabot_alerts`, `github_list_code_scanning_alerts`, `github_list_secret_scanning_alerts`, `github_create_private_repository`, `github_create_issue`, `github_update_issue`, `github_comment_issue`, `github_open_pull_request`, `github_update_pull_request`, `github_mark_pull_request_ready`, `github_update_pull_request_branch`, `github_request_pull_request_reviewers`, `github_create_pull_request_review`, `github_dispatch_workflow`, `github_rerun_workflow`, `github_cancel_workflow`, `github_create_release`, `github_mark_notifications_read`, `github_mark_notification_thread_read`, `github_mark_notification_thread_done`, `github_publish_workspace_changes`, `github_revert_pull_request_head_commit`, `github_open_file_patch_pull_request`, `github_merge_pull_request`, `github_merge_pull_requests`, `run_skill`

deny: *(empty)*

### `h7-debater`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`h7-debater`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `i10-pre-mortem`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`i10-pre-mortem`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `i15-auditor`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`i15-auditor`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `i15-planner`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`i15-planner`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `i17-test-engineer`

mode=`default` orch=`false` steps=`3` concurrent=`—` top_k=`8` auto_route=`false` scope=`i17-test-engineer`

categories: `filesystem`, `memory`

floor: *(empty)*

allow: `read_file`, `grep_files`, `list_directory`, `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `i18-docs-gardener`

mode=`default` orch=`false` steps=`3` concurrent=`—` top_k=`8` auto_route=`false` scope=`i18-docs-gardener`

categories: `filesystem`, `memory`

floor: *(empty)*

allow: `read_file`, `grep_files`, `list_directory`, `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `i19-meta-reviewer`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`i19-meta-reviewer`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `i7-archivist`

mode=`default` orch=`false` steps=`3` concurrent=`—` top_k=`8` auto_route=`false` scope=`i7-archivist`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_block_list`, `memory_archival_search`, `memory_episode_search`, `memory_shared_read`, `knowledge_search`, `knowledge_list`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`, `memory_block_write`, `memory_archival_save`, `memory_episode_save`, `memory_shared_write`, `knowledge_add`

### `i8-narrator`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`i8-narrator`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `integration-reviewer`

mode=`default` orch=`false` steps=`10` concurrent=`—` top_k=`18` auto_route=`false` scope=`integration-reviewer`

categories: `filesystem`, `vision`, `workflow`

capabilities: `code`, `tool_calling`

floor: `read_file`, `grep_files`, `workspace_inventory`, `workspace_search`, `workspace_describe`, `workspace_read`, `workspace_checkpoint_compare`, `workspace_promotion_review`, `list_directory`, `file_hash`

allow: *(empty)*

deny: *(empty)*

### `lead-teammate-lead`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`lead-teammate-lead`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `mail-specialist`

mode=`default` orch=`false` steps=`20` concurrent=`1` top_k=`12` auto_route=`true` scope=`mail-specialist`

categories: `connectors`, `toolmaker`

capabilities: `tool_calling`

floor: `connector_list_accounts`, `connector_account_health`, `run_skill`

allow: `connector_list_accounts`, `connector_account_health`, `gmail_search_messages`, `gmail_get_message`, `gmail_create_draft`, `gmail_send_draft`, `outlook_search_messages`, `outlook_get_message`, `outlook_create_draft`, `outlook_send_draft`, `run_skill`

deny: *(empty)*

### `media-asset-specialist`

mode=`default` orch=`false` steps=`18` concurrent=`—` top_k=`12` auto_route=`false` scope=`media-asset-specialist`

categories: `vision`, `filesystem`

capabilities: `vision`, `image_generation`

floor: *(empty)*

allow: *(empty)*

deny: *(empty)*

### `memory-keeper-agent`

mode=`default` orch=`false` steps=`8` concurrent=`—` top_k=`10` auto_route=`false` scope=`memory-keeper`

categories: `memory`

capabilities: `tool_calling`

floor: *(empty)*

allow: `memory_block_read`, `memory_block_write`, `memory_block_list`, `memory_archival_search`, `memory_episode_search`, `memory_shared_read`, `knowledge_search`, `knowledge_list`

deny: `write_file`, `edit_file`, `shell_exec`, `Write(**)`, `Edit(**)`, `Bash(*)`, `memory_archival_save`, `memory_episode_save`, `memory_shared_write`, `knowledge_add`

### `model-evaluator`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`model-evaluator`

floor: *(empty)*

allow: *(empty)*

deny: `Write(**)`, `Edit(**)`, `Bash(*)`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `knowledge_add`, `memory_shared_write`

### `model-qualification-worker`

mode=`bypassPermissions` orch=`false` steps=`12` concurrent=`—` top_k=`8` auto_route=`false` scope=`model-qualification-worker`

categories: `filesystem`, `rag`

capabilities: `tool_calling`

floor: `workspace_inventory`, `workspace_search`, `workspace_describe`, `workspace_read`, `read_file`, `grep_files`, `write_file`, `write_files`, `edit_file`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `shell_exec`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`, `register_plugin`, `unregister_plugin`, `delete_tool`, `delete_workflow`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `diary_write`, `knowledge_add`, `memory_shared_write`, `user_md_write`, `user_md_append`

### `pixel-agent`

mode=`default` orch=`false` steps=`10` concurrent=`—` top_k=`15` auto_route=`true` scope=`pixel-agent`

categories: `browser`, `vision`, `fleet`, `general`

capabilities: `tool_calling`

floor: `browser_browse`, `browser_screenshot`, `browser_pixel_click`, `browser_pixel_locate`, `fleet_status`, `now`

allow: `browser_browse`, `browser_screenshot`, `browser_pixel_click`, `browser_pixel_locate`, `browser_session_open`, `browser_session_close`, `browser_session_list`, `fleet_status`, `now`

deny: `write_file`, `edit_file`, `Write`, `Edit`, `Bash`, `run_shell`, `fleet_load_model`, `fleet_unload_model`, `fleet_save_preset`, `fleet_load_preset`

### `receipt-reviewer`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`receipt-reviewer`

floor: *(empty)*

allow: *(empty)*

deny: `Write(**)`, `Edit(**)`, `Bash(*)`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `knowledge_add`, `memory_shared_write`

### `red-teamer-peer`

mode=`default` orch=`false` steps=`3` concurrent=`—` top_k=`6` auto_route=`false` scope=`red-teamer-peer`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `repository-architect`

mode=`default` orch=`false` steps=`24` concurrent=`—` top_k=`16` auto_route=`false` scope=`repository-architect`

categories: `filesystem`, `system`

capabilities: `code`, `tool_calling`, `long_context`

floor: `read_file`, `grep_files`, `workspace_index`, `workspace_inventory`, `workspace_search`, `workspace_describe`, `workspace_read`, `list_directory`

allow: *(empty)*

deny: *(empty)*

### `security-auditor`

mode=`default` orch=`false` steps=`18` concurrent=`—` top_k=`12` auto_route=`true` scope=`security-auditor`

categories: `filesystem`, `memory`, `web`

capabilities: `code`, `reasoning`, `tool_calling`

floor: *(empty)*

allow: `read_file`, `grep_files`, `search_files`, `list_directory`, `memory_block_read`, `memory_block_list`, `knowledge_search`, `knowledge_list`, `memory_episode_search`, `web_search`, `web_fetch`

deny: `write_file`, `edit_file`, `Write(**)`, `Edit(**)`, `shell_exec`, `Bash(*)`, `download_file`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`

### `state-persistence-engineer`

mode=`bypassPermissions` orch=`false` steps=`24` concurrent=`—` top_k=`18` auto_route=`false` scope=`state-persistence-engineer`

categories: `filesystem`, `system`, `memory`

capabilities: `code`, `tool_calling`

floor: `read_file`, `grep_files`, `list_directory`, `write_file`, `edit_file`, `shell_exec`

allow: *(empty)*

deny: *(empty)*

### `system1-fast`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`system1-fast`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `system2-slow`

mode=`default` orch=`false` steps=`10` concurrent=`—` top_k=`12` auto_route=`false` scope=`system2-slow`

categories: `general`, `system`, `filesystem`, `memory`, `web`, `fleet`

capabilities: `reasoning`, `tool_calling`

floor: `read_file`, `web_search`, `web_fetch`, `fleet_status`

allow: `read_file`, `grep_files`, `list_files`, `knowledge_search`, `memory_block_read`, `web_search`, `web_fetch`, `fleet_status`, `now`, `Bash(rg *)`, `Bash(git diff*)`, `Bash(git status*)`

deny: `write_file`, `edit_file`, `Write`, `Edit`, `Bash(rm *)`, `Bash(mv *)`, `Bash(git push*)`, `Bash(git reset*)`, `Bash(git checkout*)`, `run_shell`, `fleet_load_model`, `fleet_unload_model`, `fleet_save_preset`, `fleet_load_preset`, `register_plugin`, `unregister_plugin`, `knowledge_add`, `memory_block_write`, `memory_shared_write`

### `test-engineer`

mode=`default` orch=`false` steps=`20` concurrent=`—` top_k=`15` auto_route=`true` scope=`test-engineer`

categories: `filesystem`, `memory`, `system`, `fleet`, `apps`

capabilities: `code`, `tool_calling`

floor: `read_file`, `workspace_inventory`, `workspace_search`, `workspace_read`, `write_file`, `write_files`, `edit_file`, `shell_exec`

allow: `list_available_tools`, `lookup_tool_schema`, `read_file`, `grep_files`, `search_files`, `workspace_inventory`, `workspace_search`, `workspace_describe`, `workspace_read`, `write_files`, `list_directory`, `file_hash`, `memory_block_read`, `memory_block_list`, `knowledge_search`, `knowledge_list`, `memory_episode_search`, `fleet_status`, `check_gpus`, `app_mesh_summary`, `app_capabilities_list`, `Bash(cd *)`, `Bash(git status)`, `Bash(git status *)`, `Bash(git diff *)`, `Bash(git log *)`, `Bash(grep *)`, `Bash(rg *)`, `Bash(pytest)`, `Bash(pytest *)`, `Bash(python -m pytest *)`, `Bash(python -m unittest *)`, `Bash(python test_*.py)`, `Bash(python *test*.py)`, `Bash(python3 -m pytest *)`, `Bash(python3 -m unittest *)`, `Bash(python3 test_*.py)`, `Bash(python3 *test*.py)`, `Bash(coverage *)`, `Bash(node --test *)`, `Bash(node --check *)`, `Bash(npm test)`, `Bash(npm test *)`, `Bash(npm run test *)`, `Bash(npm run lint *)`, `Bash(npm run typecheck *)`, `Bash(cargo test *)`, `Bash(go test *)`, `Bash(dotnet test *)`, `Bash(mvn test *)`, `Bash(gradle test *)`, `Read(**)`, `Write(tests/**)`, `Write(**/tests/**)`, `Write(**/__tests__/**)`, `Write(test_*.py)`, `Write(**/test_*.*)`, `Write(**/*_test.*)`, `Write(**/*.test.*)`, `Write(**/*.spec.*)`, `Write(**/*Test.java)`, `Write(**/*Tests.cs)`, `Edit(tests/**)`, `Edit(**/tests/**)`, `Edit(**/__tests__/**)`, `Edit(test_*.py)`, `Edit(**/test_*.*)`, `Edit(**/*_test.*)`, `Edit(**/*.test.*)`, `Edit(**/*.spec.*)`, `Edit(**/*Test.java)`, `Edit(**/*Tests.cs)`

deny: `Write(/etc/**)`, `Write(/usr/**)`, `Write(/var/**)`, `Bash(rm -rf *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git checkout *)`, `Bash(npm publish *)`, `Bash(npm install *)`, `Bash(pip install *)`, `Bash(apt *)`, `Bash(curl *)`, `Bash(wget *)`, `fleet_load_model`, `fleet_unload_model`, `fleet_save_preset`, `fleet_load_preset`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `knowledge_add`, `memory_shared_write`

### `tool-reviewer-agent`

mode=`default` orch=`false` steps=`3` concurrent=`—` top_k=`4` auto_route=`false` scope=`tool-reviewer-agent`

categories: `filesystem`, `memory`

capabilities: `tool_calling`

floor: *(empty)*

allow: `read_file`, `grep_files`, `memory_block_read`

deny: `write_file`, `edit_file`, `Write`, `Edit`, `Bash`, `run_shell`, `web_fetch`, `web_search`, `fleet_load_model`, `fleet_unload_model`, `knowledge_add`, `memory_block_write`, `memory_shared_write`, `memory_archival_save`

### `tot-judge`

mode=`default` orch=`false` steps=`1` concurrent=`—` top_k=`1` auto_route=`false` scope=`tot-judge`

categories: `memory`

floor: *(empty)*

allow: `memory_block_read`, `memory_shared_read`

deny: `write_file`, `edit_file`, `shell_exec`, `read_file`, `grep_files`, `Write(**)`, `Edit(**)`, `Bash(*)`

### `ui-ux-implementer`

mode=`bypassPermissions` orch=`false` steps=`24` concurrent=`—` top_k=`18` auto_route=`false` scope=`ui-ux-implementer`

categories: `filesystem`, `system`, `vision`

capabilities: `code`, `tool_calling`, `vision`

floor: `read_file`, `grep_files`, `list_directory`, `write_file`, `edit_file`, `shell_exec`

allow: *(empty)*

deny: *(empty)*

### `verification-runner`

mode=`default` orch=`false` steps=`3` concurrent=`—` top_k=`1` auto_route=`false` scope=`verification-runner`

categories: `system`

capabilities: `code`, `tool_calling`

floor: `shell_exec`

allow: `Bash(pytest)`, `Bash(pytest *)`, `Bash(ruff *)`, `Bash(python -m ruff *)`, `Bash(python3 -m ruff *)`, `Bash(python -m pytest *)`, `Bash(python3 -m pytest *)`, `Bash(pip-audit *)`, `Bash(python -m pip_audit *)`, `Bash(python3 -m pip_audit *)`, `Bash(python -m unittest *)`, `Bash(python3 -m unittest *)`, `Bash(node --test *)`, `Bash(node --import tsx --test *)`, `Bash(node.exe --test *)`, `Bash(node.exe --import tsx --test *)`, `Bash(npm test)`, `Bash(npm test *)`, `Bash(npm run test *)`, `Bash(npm run test:ui)`, `Bash(npm run test:ui *)`, `Bash(npm run lint *)`, `Bash(npm run typecheck *)`, `Bash(npm.cmd run check)`, `Bash(npm.cmd run check *)`, `Bash(npm.cmd run audit-cities)`, `Bash(npm.cmd run audit-cities *)`, `Bash(npm.cmd run balance-smoke)`, `Bash(npm.cmd run balance-smoke *)`, `Bash(npm.cmd run test:ui)`, `Bash(npm.cmd run test:ui *)`, `Bash(cargo test *)`, `Bash(go test *)`, `Bash(dotnet test *)`, `Bash(mvn test *)`, `Bash(gradle test *)`, `Bash(git diff *)`

deny: `Write(**)`, `Edit(**)`, `Bash(rm *)`, `Bash(git checkout *)`, `Bash(git reset *)`, `Bash(git commit *)`, `Bash(git push *)`, `Bash(npm install *)`, `Bash(pip install *)`, `Bash(curl *)`, `Bash(wget *)`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `knowledge_add`, `memory_shared_write`

### `vision-agent`

mode=`default` orch=`false` steps=`15` concurrent=`—` top_k=`15` auto_route=`true` scope=`vision-agent`

categories: `vision`, `rag`, `filesystem`, `memory`, `fleet`

capabilities: `vision`, `tool_calling`

floor: `image_validate`, `read_image_as_base64`, `describe_image`, `screenshot`, `scrape_page_visual`, `read_file`, `fleet_status`

allow: `image_validate`, `read_image_as_base64`, `describe_image`, `screenshot`, `scrape_page_visual`, `extract_entities`, `read_file`, `grep_files`, `list_directory`, `knowledge_search`, `knowledge_list`, `memory_block_read`, `memory_block_list`, `memory_episode_search`, `fleet_status`

deny: `write_file`, `edit_file`, `Write(**)`, `Edit(**)`, `Bash(rm *)`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`

### `web-automation-builder`

mode=`bypassPermissions` orch=`false` steps=`26` concurrent=`1` top_k=`22` auto_route=`false` scope=`web-automation-builder`

categories: `filesystem`, `system`, `browser`, `web_workflow`, `vision`, `web`, `rag`, `memory`

capabilities: `code`, `tool_calling`

floor: `web_search`, `web_fetch`, `browser_session_open`, `browser_snapshot`, `browser_act`, `browser_screenshot`, `browser_plan_compile`, `browser_plan_preview`, `read_file`, `grep_files`

allow: *(empty)*

deny: `Bash(rm *)`, `Bash(mv *)`, `Bash(git push *)`, `Bash(git commit *)`, `Bash(git reset *)`, `Bash(git rebase *)`, `Bash(git checkout *)`, `Bash(git merge *)`, `Bash(curl *)`, `Bash(wget *)`, `Bash(apt *)`, `Bash(sudo *)`, `Bash(2captcha *)`, `Bash(anti-captcha *)`, `Bash(deathbycaptcha *)`, `Bash(capsolver *)`, `Bash(capmonster *)`, `fleet_load_model`, `fleet_unload_model`, `fleet_load_preset`, `fleet_save_preset`, `register_plugin`, `unregister_plugin`, `delete_tool`, `delete_workflow`, `memory_block_write`, `memory_block_delete`, `memory_episode_save`, `diary_write`, `knowledge_add`, `memory_shared_write`, `user_md_write`, `user_md_append`
