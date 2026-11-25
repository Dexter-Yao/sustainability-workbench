-- ABOUTME(en): Native SQLite schema for attachments, evidence, run details and audit records.
-- ABOUTME(en): Accounts, reports and scheduling state are initialized by their owning modules.


CREATE TABLE account_operator_permissions (
    account_id UUID_TEXT NOT NULL,
    permission TEXT NOT NULL,
    reason TEXT NOT NULL,
    granted_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((permission = 'internal_audit_reviewer')),
    CHECK ((length(trim(reason)) > 0)),
    PRIMARY KEY (account_id, permission),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);

CREATE TABLE block_material_decision_materials (
    decision_id UUID_TEXT NOT NULL,
    material_id UUID_TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    CHECK ((ordinal >= 1)),
    UNIQUE (decision_id, ordinal),
    PRIMARY KEY (decision_id, material_id),
    FOREIGN KEY (decision_id) REFERENCES block_material_decisions(id) ON DELETE RESTRICT
);

CREATE TABLE block_material_decisions (
    id UUID_TEXT NOT NULL,
    mapping_run_id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    snapshot_id UUID_TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    block_id TEXT NOT NULL,
    disposition TEXT NOT NULL,
    material_ids JSON_TEXT DEFAULT '[]' NOT NULL,
    reason TEXT NOT NULL,
    decision_payload JSON_TEXT NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((length(trim(block_id)) > 0)),
    CHECK ((disposition IN ('supported', 'partially_supported', 'context_only', 'needs_attention', 'not_applicable'))),
    CHECK ((json_type(decision_payload) = 'object')),
    CHECK ((length(trim(reason)) > 0)),
    PRIMARY KEY (id),
    UNIQUE (mapping_run_id, block_id),
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (mapping_run_id) REFERENCES mapping_run_details(id) ON DELETE RESTRICT,
    FOREIGN KEY (snapshot_id) REFERENCES material_set_snapshots(id) ON DELETE RESTRICT
);

CREATE TABLE evidence_assets (
    id UUID_TEXT DEFAULT (new_uuid()) NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    material_source_id UUID_TEXT NOT NULL,
    intended_use TEXT NOT NULL,
    rights_confirmed INTEGER NOT NULL,
    approved INTEGER DEFAULT false NOT NULL,
    alt_text TEXT NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    caption TEXT,
    width_px INTEGER,
    height_px INTEGER,
    crop_x REAL,
    crop_y REAL,
    crop_width REAL,
    crop_height REAL,
    duplicate_of_asset_id UUID_TEXT,
    status TEXT DEFAULT 'confirmed' NOT NULL,
    version INTEGER DEFAULT 1 NOT NULL,
    fingerprint TEXT DEFAULT '0000000000000000000000000000000000000000000000000000000000000000' NOT NULL,
    updated_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    placement_scope_id TEXT,
    caption_source TEXT DEFAULT 'agent' NOT NULL,
    category TEXT,
    certificate_fact JSON_TEXT,
    certificate_fact_source TEXT,
    CHECK ((length(trim(alt_text)) > 0)),
    CHECK ((caption_source IN ('agent', 'user'))),
    CHECK (((category IS NULL) OR (category IN ('certificate_or_award', 'photo', 'document_scan', 'other')))),
    CHECK ((((certificate_fact_source IS NULL) AND (certificate_fact IS NULL)) OR (certificate_fact_source IN ('agent', 'user')))),
    CHECK ((((width_px IS NULL) AND (height_px IS NULL)) OR ((width_px > 0) AND (height_px > 0)))),
    CHECK ((((crop_x IS NULL) AND (crop_y IS NULL) AND (crop_width IS NULL) AND (crop_height IS NULL)) OR ((crop_x >= (0)) AND (crop_x <= (1)) AND ((crop_y >= (0)) AND (crop_y <= (1))) AND (crop_width > (0)) AND (crop_width <= (1)) AND (crop_height > (0)) AND (crop_height <= (1)) AND ((crop_x + crop_width) <= (1)) AND ((crop_y + crop_height) <= (1))))),
    CHECK (((duplicate_of_asset_id IS NULL) OR (duplicate_of_asset_id <> id))),
    CHECK ((fingerprint REGEXP '^[0-9a-f]{64}$')),
    CHECK ((length(trim(intended_use)) > 0)),
    CHECK ((status IN ('confirmed', 'superseded'))),
    CHECK ((version >= 1)),
    PRIMARY KEY (id),
    UNIQUE (report_id, material_source_id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
    FOREIGN KEY (duplicate_of_asset_id) REFERENCES evidence_assets(id) ON DELETE SET NULL,
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE CASCADE
);

CREATE TABLE file_agent_run_details (
    id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    binding_id UUID_TEXT NOT NULL,
    source_id UUID_TEXT NOT NULL,
    declaration_revision_id UUID_TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    harness_version TEXT NOT NULL,
    input_payload JSON_TEXT NOT NULL,
    output_payload JSON_TEXT,
    checkpoint JSON_TEXT,
    receipt JSON_TEXT,
    dossier_id UUID_TEXT,
    CHECK (((checkpoint IS NULL) OR (json_type(checkpoint) = 'object'))),
    CHECK ((length(trim(harness_version)) > 0)),
    CHECK ((length(trim(idempotency_key)) > 0)),
    CHECK ((input_fingerprint REGEXP '^[0-9a-f]{64}$')),
    CHECK ((json_type(input_payload) = 'object')),
    CHECK (((output_payload IS NULL) OR (json_type(output_payload) = 'object'))),
    CHECK (((receipt IS NULL) OR (json_type(receipt) = 'object'))),
    PRIMARY KEY (id),
    UNIQUE (report_id, idempotency_key),
    FOREIGN KEY (binding_id) REFERENCES report_material_bindings(id) ON DELETE RESTRICT,
    FOREIGN KEY (declaration_revision_id) REFERENCES user_file_declaration_revisions(id) ON DELETE RESTRICT,
    FOREIGN KEY (dossier_id) REFERENCES file_dossiers(id) ON DELETE RESTRICT,
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (source_id, workspace_id) REFERENCES material_sources(id, workspace_id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, account_id) REFERENCES material_workspaces(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (id, report_id, account_id) REFERENCES worker_runs(id, report_id, account_id) ON DELETE RESTRICT
);

CREATE TABLE file_dossiers (
    id UUID_TEXT NOT NULL,
    run_id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    binding_id UUID_TEXT NOT NULL,
    source_id UUID_TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    declaration_revision INTEGER NOT NULL,
    dossier_fingerprint TEXT NOT NULL,
    dossier_payload JSON_TEXT NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    superseded_at UTC_TEXT,
    CHECK ((declaration_revision >= 1)),
    CHECK ((dossier_fingerprint REGEXP '^[0-9a-f]{64}$')),
    CHECK ((json_type(dossier_payload) = 'object')),
    CHECK ((source_sha256 REGEXP '^[0-9a-f]{64}$')),
    PRIMARY KEY (id),
    UNIQUE (run_id),
    FOREIGN KEY (binding_id) REFERENCES report_material_bindings(id) ON DELETE RESTRICT,
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (run_id) REFERENCES file_agent_run_details(id) ON DELETE RESTRICT,
    FOREIGN KEY (source_id, workspace_id) REFERENCES material_sources(id, workspace_id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, account_id) REFERENCES material_workspaces(id, account_id) ON DELETE RESTRICT
);

CREATE TABLE generation_runs (
    id TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    request_id TEXT DEFAULT '' NOT NULL,
    report_id UUID_TEXT NOT NULL,
    block_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    model_id TEXT NOT NULL,
    model_invocations INTEGER DEFAULT 0 NOT NULL,
    provider_requests INTEGER DEFAULT 0 NOT NULL,
    tool_calls INTEGER DEFAULT 0 NOT NULL,
    input_tokens INTEGER DEFAULT 0 NOT NULL,
    output_tokens INTEGER DEFAULT 0 NOT NULL,
    cache_write_tokens INTEGER DEFAULT 0 NOT NULL,
    cache_read_tokens INTEGER DEFAULT 0 NOT NULL,
    duration_ms INTEGER DEFAULT 0 NOT NULL,
    transport_attempts INTEGER DEFAULT 0 NOT NULL,
    status TEXT DEFAULT 'running' NOT NULL,
    error_code TEXT DEFAULT '' NOT NULL,
    started_at UTC_TEXT NOT NULL,
    finished_at UTC_TEXT,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    updated_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((cache_read_tokens >= 0)),
    CHECK ((cache_write_tokens >= 0)),
    CHECK ((((status = 'running') AND (finished_at IS NULL)) OR ((status IN ('succeeded', 'failed')) AND (finished_at IS NOT NULL)))),
    CHECK ((duration_ms >= 0)),
    CHECK ((input_tokens >= 0)),
    CHECK ((model_invocations >= 0)),
    CHECK ((output_tokens >= 0)),
    CHECK ((provider_requests >= 0)),
    CHECK ((status IN ('running', 'succeeded', 'failed'))),
    CHECK ((tool_calls >= 0)),
    CHECK ((transport_attempts >= 0)),
    PRIMARY KEY (id),
    FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE
);

CREATE TABLE image_agent_run_details (
    id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    binding_id UUID_TEXT NOT NULL,
    source_id UUID_TEXT NOT NULL,
    declaration_revision_id UUID_TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    harness_version TEXT NOT NULL,
    input_payload JSON_TEXT NOT NULL,
    output_payload JSON_TEXT,
    receipt JSON_TEXT,
    CHECK ((length(trim(harness_version)) > 0)),
    CHECK ((length(trim(idempotency_key)) > 0)),
    CHECK ((input_fingerprint REGEXP '^[0-9a-f]{64}$')),
    CHECK ((json_type(input_payload) = 'object')),
    CHECK (((output_payload IS NULL) OR (json_type(output_payload) = 'object'))),
    CHECK (((receipt IS NULL) OR (json_type(receipt) = 'object'))),
    PRIMARY KEY (id),
    UNIQUE (report_id, idempotency_key),
    FOREIGN KEY (binding_id) REFERENCES report_material_bindings(id) ON DELETE RESTRICT,
    FOREIGN KEY (declaration_revision_id) REFERENCES user_file_declaration_revisions(id) ON DELETE RESTRICT,
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (source_id, workspace_id) REFERENCES material_sources(id, workspace_id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, account_id) REFERENCES material_workspaces(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (id, report_id, account_id) REFERENCES worker_runs(id, report_id, account_id) ON DELETE RESTRICT
);

CREATE TABLE material_events (
    id INTEGER PRIMARY KEY,
    workspace_id UUID_TEXT NOT NULL,
    source_id UUID_TEXT,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload JSON_TEXT DEFAULT '{}' NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((actor IN ('user', 'operator', 'system', 'agent'))),
    CHECK ((length(trim(event_type)) > 0)),
    FOREIGN KEY (source_id) REFERENCES material_sources(id) ON DELETE SET NULL,
    FOREIGN KEY (workspace_id) REFERENCES material_workspaces(id) ON DELETE CASCADE
);

CREATE TABLE mapping_run_details (
    id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    snapshot_id UUID_TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    mapping_policy_id TEXT NOT NULL,
    harness_version TEXT NOT NULL,
    input_payload JSON_TEXT NOT NULL,
    result_payload JSON_TEXT,
    receipt JSON_TEXT,
    CHECK ((length(trim(harness_version)) > 0)),
    CHECK ((length(trim(idempotency_key)) > 0)),
    CHECK ((input_fingerprint REGEXP '^[0-9a-f]{64}$')),
    CHECK ((json_type(input_payload) = 'object')),
    CHECK ((length(trim(mapping_policy_id)) > 0)),
    CHECK (((receipt IS NULL) OR (json_type(receipt) = 'object'))),
    CHECK (((result_payload IS NULL) OR (json_type(result_payload) = 'object'))),
    CHECK ((length(trim(scope_id)) > 0)),
    PRIMARY KEY (id),
    UNIQUE (report_id, idempotency_key),
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (snapshot_id) REFERENCES material_set_snapshots(id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, account_id) REFERENCES material_workspaces(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (id, report_id, account_id) REFERENCES worker_runs(id, report_id, account_id) ON DELETE RESTRICT
);

CREATE TABLE material_set_snapshots (
    id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    snapshot_payload JSON_TEXT NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((input_fingerprint REGEXP '^[0-9a-f]{64}$')),
    CHECK ((json_type(snapshot_payload) = 'object')),
    UNIQUE (id, report_id, account_id),
    PRIMARY KEY (id),
    UNIQUE (report_id, input_fingerprint),
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, account_id) REFERENCES material_workspaces(id, account_id) ON DELETE RESTRICT
);

CREATE TABLE material_sources (
    id UUID_TEXT DEFAULT (new_uuid()) NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    source_label TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    object_path TEXT NOT NULL,
    kind TEXT NOT NULL,
    media_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    scope_kind TEXT DEFAULT 'uncertain' NOT NULL,
    report_section_ids JSON_TEXT DEFAULT '[]' NOT NULL,
    status TEXT DEFAULT 'uploading' NOT NULL,
    normalized_material JSON_TEXT,
    processing_steps JSON_TEXT DEFAULT '[]' NOT NULL,
    error JSON_TEXT,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    updated_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    deleted_at UTC_TEXT,
    CHECK (((status = 'deleted') = (deleted_at IS NOT NULL))),
    CHECK ((((scope_kind = 'topics') AND (json_array_length(report_section_ids) > 0)) OR ((scope_kind <> 'topics') AND (json_array_length(report_section_ids) = 0)))),
    CHECK ((kind IN ('pdf', 'docx', 'xlsx', 'pptx', 'png', 'jpeg', 'webp'))),
    CHECK ((object_path NOT REGEXP '(^|/)\.\.(/|$)')),
    CHECK ((length(trim(original_filename)) > 0)),
    CHECK ((scope_kind IN ('profile', 'topics', 'uncertain'))),
    CHECK ((sha256 REGEXP '^[0-9a-f]{64}$')),
    CHECK (((size_bytes > 0) AND (size_bytes <= 20971520))),
    CHECK ((length(trim(source_label)) > 0)),
    CHECK ((status IN ('uploading', 'queued', 'processing', 'ready', 'needs_attention', 'failed', 'deleted'))),
    UNIQUE (id, workspace_id),
    UNIQUE (object_path),
    PRIMARY KEY (id),
    FOREIGN KEY (workspace_id, account_id) REFERENCES material_workspaces(id, account_id) ON DELETE CASCADE
);

CREATE TABLE material_workspaces (
    id UUID_TEXT DEFAULT (new_uuid()) NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    adapter_id TEXT NOT NULL,
    contract_version TEXT NOT NULL,
    status TEXT DEFAULT 'active' NOT NULL,
    state JSON_TEXT DEFAULT '{gaps: [], facts: [], turns: [], version: 1, proposals: [], clarifications: [], topic_primary_input_modes: {}}' NOT NULL,
    state_seq INTEGER DEFAULT 1 NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    updated_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    material_set_confirmed_at UTC_TEXT,
    material_set_confirmed_fingerprint TEXT,
    CHECK ((length(trim(adapter_id)) > 0)),
    CHECK ((state_seq >= 1)),
    CHECK ((status IN ('active', 'completed', 'archived'))),
    UNIQUE (id, account_id),
    UNIQUE (id, report_id),
    PRIMARY KEY (id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE CASCADE
);

CREATE TABLE report_lineage_edges (
    id UUID_TEXT DEFAULT (new_uuid()) NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    adapter_id TEXT NOT NULL,
    edge_kind TEXT NOT NULL,
    from_kind TEXT NOT NULL,
    from_ref TEXT NOT NULL,
    to_kind TEXT NOT NULL,
    to_ref TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    explanation TEXT NOT NULL,
    source_id UUID_TEXT,
    source_sha256 TEXT,
    fragment_id TEXT,
    fragment_locator JSON_TEXT,
    run_id UUID_TEXT,
    report_state_seq INTEGER,
    input_fingerprint TEXT,
    context_fingerprint TEXT,
    status TEXT DEFAULT 'active' NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((adapter_id IN ('simplified-report-input@2', 'comprehensive-evidence@2'))),
    CHECK (((context_fingerprint IS NULL) OR (context_fingerprint REGEXP '^[0-9a-f]{64}$'))),
    CHECK ((decision IN ('candidate', 'confirmed', 'auto_applied', 'held_low_confidence', 'blocked_conflict', 'invalid', 'not_applicable'))),
    CHECK ((edge_kind IN ('source_fragment_to_input_resolution', 'input_resolution_to_report_input', 'source_fragment_to_fact', 'fact_to_report_input', 'report_input_to_block', 'evidence_fact_to_requirement', 'requirement_to_gap', 'blueprint_to_block', 'block_to_claim', 'block_to_artifact'))),
    CHECK (((input_fingerprint IS NULL) OR (input_fingerprint REGEXP '^[0-9a-f]{64}$'))),
    CHECK (((length(trim(from_kind)) > 0) AND (length(trim(from_ref)) > 0) AND (length(trim(to_kind)) > 0) AND (length(trim(to_ref)) > 0) AND (length(trim(reason_code)) > 0) AND (length(trim(explanation)) > 0))),
    CHECK (((report_state_seq IS NULL) OR (report_state_seq >= 1))),
    CHECK (((source_sha256 IS NULL) OR (source_sha256 REGEXP '^[0-9a-f]{64}$'))),
    CHECK ((status IN ('active', 'stale', 'superseded'))),
    PRIMARY KEY (id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE CASCADE,
    FOREIGN KEY (source_id) REFERENCES material_sources(id) ON DELETE RESTRICT
);

CREATE TABLE report_material_bindings (
    id UUID_TEXT DEFAULT (new_uuid()) NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    source_id UUID_TEXT NOT NULL,
    status TEXT DEFAULT 'active' NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    updated_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    removed_at UTC_TEXT,
    superseded_at UTC_TEXT,
    CHECK ((status IN ('active', 'removed', 'superseded'))),
    CHECK ((((status = 'active') AND (removed_at IS NULL) AND (superseded_at IS NULL)) OR ((status = 'removed') AND (removed_at IS NOT NULL) AND (superseded_at IS NULL)) OR ((status = 'superseded') AND (removed_at IS NULL) AND (superseded_at IS NOT NULL)))),
    PRIMARY KEY (id),
    FOREIGN KEY (source_id, workspace_id) REFERENCES material_sources(id, workspace_id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id) REFERENCES material_workspaces(id) ON DELETE CASCADE
);

CREATE TABLE section_regeneration_batches (
    id UUID_TEXT DEFAULT (new_uuid()) NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    section_key TEXT NOT NULL,
    mode TEXT NOT NULL,
    expected_block_ids JSON_TEXT NOT NULL,
    status TEXT NOT NULL,
    idempotency_key UUID_TEXT NOT NULL,
    base_state_seq INTEGER NOT NULL,
    lease_expires_at UTC_TEXT NOT NULL,
    started_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    finished_at UTC_TEXT,
    failure_reason TEXT,
    result JSON_TEXT DEFAULT '{}' NOT NULL,
    input_fingerprint TEXT NOT NULL,
    CHECK ((base_state_seq >= 1)),
    CHECK ((((status = 'started') AND (finished_at IS NULL)) OR ((status IN ('succeeded', 'failed')) AND (finished_at IS NOT NULL)))),
    CHECK ((input_fingerprint REGEXP '^[0-9a-f]{64}$')),
    CHECK ((mode IN ('initial', 'regeneration'))),
    CHECK ((status IN ('started', 'succeeded', 'failed'))),
    UNIQUE (account_id, idempotency_key),
    PRIMARY KEY (id),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE CASCADE
);

CREATE TABLE lightweight_report_generation_events (
    id INTEGER PRIMARY KEY,
    run_id UUID_TEXT NOT NULL,
    account_id UUID_TEXT NOT NULL,
    report_id UUID_TEXT NOT NULL,
    event_type TEXT NOT NULL,
    user_message TEXT NOT NULL,
    current_object TEXT,
    action_required INTEGER DEFAULT false NOT NULL,
    payload JSON_TEXT DEFAULT '{}' NOT NULL,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((length(trim(user_message)) > 0)),
    CHECK ((json_type(payload) = 'object')),
    CHECK ((event_type IN ('queued', 'started', 'block_started', 'block_completed', 'report_saved', 'artifacts_ready', 'export_blocked', 'failed', 'superseded'))),
    FOREIGN KEY (report_id, account_id) REFERENCES reports(id, account_id) ON DELETE RESTRICT,
    FOREIGN KEY (run_id, report_id, account_id) REFERENCES worker_runs(id, report_id, account_id) ON DELETE RESTRICT
);

CREATE TABLE user_file_declaration_revisions (
    id UUID_TEXT DEFAULT (new_uuid()) NOT NULL,
    binding_id UUID_TEXT NOT NULL,
    workspace_id UUID_TEXT NOT NULL,
    revision INTEGER NOT NULL,
    description TEXT NOT NULL,
    role TEXT NOT NULL,
    topic_tags JSON_TEXT NOT NULL,
    asset_title TEXT,
    created_at UTC_TEXT DEFAULT (utc_now()) NOT NULL,
    CHECK ((((role = 'layout_asset') AND ((asset_title IS NULL) OR ((length(trim(asset_title)) >= 1) AND (length(trim(asset_title)) <= 100)))) OR ((role = 'semantic_material') AND (asset_title IS NULL)))),
    CHECK (((length(trim(description)) = 0) OR ((length(trim(description)) >= 10) AND (length(trim(description)) <= 140)))),
    CHECK ((revision >= 1)),
    CHECK ((role IN ('semantic_material', 'layout_asset'))),
    CHECK (((json_array_length(topic_tags) >= 1) AND (json_array_length(topic_tags) <= 24))),
    UNIQUE (binding_id, revision),
    PRIMARY KEY (id),
    FOREIGN KEY (binding_id) REFERENCES report_material_bindings(id) ON DELETE CASCADE,
    FOREIGN KEY (workspace_id) REFERENCES material_workspaces(id) ON DELETE CASCADE
);

CREATE INDEX block_material_decisions_block_idx ON block_material_decisions (report_id, block_id, created_at DESC);

CREATE UNIQUE INDEX file_dossiers_one_current_binding_idx ON file_dossiers (binding_id) WHERE (superseded_at IS NULL);

CREATE INDEX file_dossiers_report_idx ON file_dossiers (account_id, report_id, created_at DESC);

CREATE INDEX generation_runs_observation_idx ON generation_runs (created_at, operation, model_id);

CREATE INDEX generation_runs_report_idx ON generation_runs (report_id, created_at);

CREATE INDEX material_events_workspace_idx ON material_events (workspace_id, id);

CREATE INDEX material_set_snapshots_report_idx ON material_set_snapshots (account_id, report_id, created_at DESC);

CREATE INDEX material_sources_workspace_idx ON material_sources (workspace_id, created_at);

CREATE UNIQUE INDEX material_sources_workspace_sha256_active_idx ON material_sources (workspace_id, sha256) WHERE (status <> 'deleted');

CREATE INDEX material_workspaces_account_idx ON material_workspaces (account_id, updated_at DESC);

CREATE UNIQUE INDEX material_workspaces_one_active_report_idx ON material_workspaces (report_id) WHERE (status = 'active');

CREATE INDEX report_lineage_edges_report_idx ON report_lineage_edges (account_id, report_id, created_at);

CREATE INDEX report_lineage_edges_source_idx ON report_lineage_edges (source_id) WHERE (source_id IS NOT NULL);

CREATE UNIQUE INDEX report_material_bindings_one_active_source_idx ON report_material_bindings (source_id) WHERE (status = 'active');

CREATE INDEX report_material_bindings_workspace_idx ON report_material_bindings (workspace_id, status, created_at);

CREATE UNIQUE INDEX section_regeneration_batches_one_started_idx ON section_regeneration_batches (report_id, section_key) WHERE (status = 'started');

CREATE INDEX section_regeneration_batches_section_idx ON section_regeneration_batches (report_id, section_key, started_at DESC);

CREATE INDEX lightweight_report_generation_events_run_idx ON lightweight_report_generation_events (run_id, id);

CREATE INDEX user_file_declaration_revisions_binding_idx ON user_file_declaration_revisions (binding_id, revision DESC);

CREATE VIEW file_agent_runs AS
SELECT details.*, run.status, run.attempt, run.max_attempts, run.leased_by,
       run.lease_token, run.lease_expires_at, run.failure_code, run.created_at,
       run.started_at, run.finished_at, run.updated_at,
       CASE WHEN run.status = 'superseded' THEN run.updated_at END AS superseded_at
FROM file_agent_run_details AS details JOIN worker_runs AS run ON run.id = details.id
WHERE run.kind = 'file_agent';

CREATE VIEW image_agent_runs AS
SELECT details.*, run.status, run.attempt, run.max_attempts, run.leased_by,
       run.lease_token, run.lease_expires_at, run.failure_code, run.created_at,
       run.started_at, run.finished_at, run.updated_at,
       CASE WHEN run.status = 'superseded' THEN run.updated_at END AS superseded_at
FROM image_agent_run_details AS details JOIN worker_runs AS run ON run.id = details.id
WHERE run.kind = 'image_agent';

CREATE VIEW material_mapping_runs AS
SELECT details.*, run.status, run.attempt, run.max_attempts, run.leased_by,
       run.lease_token, run.lease_expires_at, run.failure_code, run.created_at,
       run.started_at, run.finished_at, run.updated_at,
       CASE WHEN run.status = 'superseded' THEN run.updated_at END AS superseded_at
FROM mapping_run_details AS details JOIN worker_runs AS run ON run.id = details.id
WHERE run.kind = 'mapping' AND run.scope_id = details.scope_id;

CREATE VIEW current_file_declarations AS
SELECT revision.*
FROM user_file_declaration_revisions AS revision
WHERE revision.revision = (
    SELECT max(candidate.revision) FROM user_file_declaration_revisions AS candidate
    WHERE candidate.binding_id = revision.binding_id
);
