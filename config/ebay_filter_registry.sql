-- Production-ready PostgreSQL 15+ Schema for eBay Filter Compatibility Registry
-- Enforces versioned capabilities, channel distinctions, evidence tracking, and history snapshotting.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS marketplaces (
    marketplace_id TEXT PRIMARY KEY,
    locale TEXT,
    currency_code CHAR(3),
    active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS channels (
    channel_id TEXT PRIMARY KEY
        CHECK (channel_id IN (
            'website', 'android', 'ios',
            'browse_api', 'taxonomy_api'
        )),
    display_name TEXT NOT NULL
);

INSERT INTO channels (channel_id, display_name)
VALUES
    ('website', 'Desktop Website'),
    ('android', 'Android Application'),
    ('ios', 'iOS Application'),
    ('browse_api', 'Browse API'),
    ('taxonomy_api', 'Taxonomy API')
ON CONFLICT (channel_id) DO UPDATE SET display_name = EXCLUDED.display_name;

CREATE TABLE IF NOT EXISTS categories (
    marketplace_id TEXT NOT NULL
        REFERENCES marketplaces(marketplace_id),
    category_tree_id TEXT NOT NULL,
    category_tree_version TEXT,
    category_id TEXT NOT NULL,
    parent_category_id TEXT,
    category_name TEXT,
    is_leaf BOOLEAN NOT NULL DEFAULT FALSE,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    PRIMARY KEY (
        marketplace_id,
        category_tree_id,
        category_id
    )
);

CREATE INDEX IF NOT EXISTS idx_categories_leaf
    ON categories (marketplace_id, category_tree_id)
    WHERE is_leaf = TRUE;

CREATE TABLE IF NOT EXISTS filter_definitions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filter_id TEXT NOT NULL UNIQUE,
    canonical_name TEXT NOT NULL,
    filter_type TEXT NOT NULL
        CHECK (filter_type IN (
            'standard', 'category_aspect',
            'sort', 'derived_constraint'
        )),
    description TEXT,
    value_type TEXT NOT NULL DEFAULT 'unknown'
        CHECK (value_type IN (
            'string', 'number', 'boolean',
            'enum', 'range', 'multi_value',
            'object', 'unknown'
        )),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS category_aspects (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    marketplace_id TEXT NOT NULL,
    category_tree_id TEXT NOT NULL,
    category_id TEXT NOT NULL,
    aspect_name TEXT NOT NULL,
    aspect_name_normalized TEXT NOT NULL,
    cardinality TEXT
        CHECK (cardinality IN (
            'single', 'multi', 'unknown'
        )),
    value_type TEXT NOT NULL DEFAULT 'unknown',
    values_metadata JSONB NOT NULL DEFAULT '[]'::jsonb,
    source TEXT NOT NULL DEFAULT 'taxonomy_api',
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    FOREIGN KEY (
        marketplace_id, category_tree_id, category_id
    ) REFERENCES categories (
        marketplace_id, category_tree_id, category_id
    ),

    UNIQUE (
        marketplace_id, category_tree_id,
        category_id, aspect_name_normalized
    )
);

CREATE TABLE IF NOT EXISTS test_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    suite_name TEXT NOT NULL,
    environment TEXT NOT NULL,
    marketplace_id TEXT NOT NULL
        REFERENCES marketplaces(marketplace_id),
    build_version TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN (
            'running', 'passed', 'failed',
            'partial', 'cancelled'
        )),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS capabilities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filter_definition_id UUID NOT NULL
        REFERENCES filter_definitions(id),
    marketplace_id TEXT NOT NULL
        REFERENCES marketplaces(marketplace_id),
    category_tree_id TEXT,
    category_id TEXT,
    channel_id TEXT NOT NULL
        REFERENCES channels(channel_id),

    support_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK (support_status IN (
            'supported', 'partial',
            'unsupported', 'unknown'
        )),
    support_mode TEXT NOT NULL DEFAULT 'none'
        CHECK (support_mode IN (
            'native', 'derived', 'post_filter',
            'metadata_only', 'none'
        )),
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN (
            'unverified', 'passed', 'failed', 'stale'
        )),

    mapping JSONB NOT NULL DEFAULT '{}'::jsonb,
    conditions JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations JSONB NOT NULL DEFAULT '[]'::jsonb,

    client_version TEXT,
    confidence NUMERIC(5,4)
        CHECK (confidence BETWEEN 0 AND 1),

    valid_from TIMESTAMPTZ,
    valid_until TIMESTAMPTZ,
    verified_at TIMESTAMPTZ,
    last_test_run_id UUID REFERENCES test_runs(id),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision > 0),

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CHECK (
        category_id IS NOT NULL
        OR category_tree_id IS NULL
    ),
    CHECK (
        valid_until IS NULL
        OR valid_from IS NULL
        OR valid_until > valid_from
    ),
    UNIQUE NULLS NOT DISTINCT (
        filter_definition_id,
        marketplace_id,
        category_tree_id,
        category_id,
        channel_id
    )
);

CREATE INDEX IF NOT EXISTS idx_capabilities_lookup
    ON capabilities (
        marketplace_id, category_id,
        channel_id, support_status
    );

CREATE INDEX IF NOT EXISTS idx_capabilities_mapping
    ON capabilities USING GIN (mapping);

CREATE TABLE IF NOT EXISTS evidence (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    capability_id UUID NOT NULL
        REFERENCES capabilities(id),
    evidence_type TEXT NOT NULL
        CHECK (evidence_type IN (
            'official_documentation',
            'ui_observation',
            'api_response',
            'automated_test',
            'manual_review'
        )),
    source_uri TEXT,
    content_hash TEXT,
    observation JSONB NOT NULL DEFAULT '{}'::jsonb,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_evidence_capability_time
    ON evidence (capability_id, observed_at DESC);

CREATE TABLE IF NOT EXISTS test_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    test_run_id UUID NOT NULL REFERENCES test_runs(id),
    capability_id UUID NOT NULL REFERENCES capabilities(id),
    case_id TEXT NOT NULL,
    outcome TEXT NOT NULL
        CHECK (outcome IN (
            'passed', 'failed', 'unknown',
            'skipped', 'error'
        )),
    request_hash TEXT,
    request_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    response_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_details JSONB,
    tested_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_test_results_run
    ON test_results (test_run_id, outcome);

CREATE INDEX IF NOT EXISTS idx_test_results_capability
    ON test_results (capability_id, tested_at DESC);

CREATE TABLE IF NOT EXISTS capability_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    capability_id UUID NOT NULL REFERENCES capabilities(id),
    revision INTEGER NOT NULL,
    snapshot JSONB NOT NULL,
    change_reason TEXT,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    changed_by TEXT,
    UNIQUE (capability_id, revision)
);

-- Trigger to record capability snapshot before update, increment revision, and update updated_at
CREATE OR REPLACE FUNCTION snapshot_capability_update()
RETURNS TRIGGER AS $$
BEGIN
    INSERT INTO capability_history (
        capability_id,
        revision,
        snapshot,
        change_reason,
        changed_at,
        changed_by
    ) VALUES (
        OLD.id,
        OLD.revision,
        to_jsonb(OLD),
        COALESCE(current_setting('app.change_reason', true), 'capability_updated'),
        now(),
        COALESCE(current_setting('app.changed_by', true), 'system')
    );

    NEW.revision := OLD.revision + 1;
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_snapshot_capability_update ON capabilities;
CREATE TRIGGER trg_snapshot_capability_update
BEFORE UPDATE ON capabilities
FOR EACH ROW
EXECUTE FUNCTION snapshot_capability_update();

-- Index to accelerate capability_history lookups by capability and revision
CREATE INDEX IF NOT EXISTS idx_capability_history_lookup
    ON capability_history (capability_id, revision);

-- ============================================================================
-- Registry Releases: point-in-time versioned snapshots of the entire registry
-- state. Each release captures a complete JSONB export of all capabilities at a
-- given moment so that historical comparisons can be made across API versions.
-- ============================================================================
CREATE TABLE IF NOT EXISTS registry_releases (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    release_tag TEXT NOT NULL UNIQUE,       -- e.g. "v1.0.0" or "2026-Q4"
    release_type TEXT NOT NULL DEFAULT 'patch'
        CHECK (release_type IN ('major', 'minor', 'patch', 'hotfix')),
    marketplace_id TEXT NOT NULL
        REFERENCES marketplaces(marketplace_id),
    category_scope JSONB NOT NULL DEFAULT '[]'::jsonb,  -- list of seeded category IDs
    filter_count INTEGER NOT NULL DEFAULT 0,            -- total number of filters in this release
    channel_count INTEGER NOT NULL DEFAULT 5,           -- number of tracked channels
    snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,        -- full capability matrix snapshot
    change_summary TEXT,                                -- human-readable release notes
    released_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    released_by TEXT NOT NULL DEFAULT 'system',
    is_current BOOLEAN NOT NULL DEFAULT FALSE
);

-- Only one release can be current at a time
CREATE UNIQUE INDEX IF NOT EXISTS idx_registry_releases_current
    ON registry_releases (is_current)
    WHERE is_current = TRUE;

CREATE INDEX IF NOT EXISTS idx_registry_releases_marketplace
    ON registry_releases (marketplace_id, released_at DESC);

-- ============================================================================
-- Relational Mapping Tables & Views for Multi-Source Reconciliation
-- Reconciles Browse API, Taxonomy API, Desktop Website, Android, and iOS.
-- ============================================================================

-- 12. API Capabilities: tracks endpoint-level parameter support per method
CREATE TABLE IF NOT EXISTS api_capabilities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filter_id TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    http_method TEXT NOT NULL DEFAULT 'GET',
    parameter_name TEXT NOT NULL,
    is_supported BOOLEAN NOT NULL DEFAULT TRUE,
    support_mode TEXT NOT NULL DEFAULT 'native'
        CHECK (support_mode IN ('native', 'derived', 'post_filter', 'metadata_only', 'none')),
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'passed', 'failed', 'stale')),
    depends_on TEXT,
    last_verified_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_api_capabilities_lookup
    ON api_capabilities (filter_id, endpoint, is_supported);

-- 13. UI Observations: tracks observed controls across website and mobile apps
CREATE TABLE IF NOT EXISTS ui_observations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filter_id TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    platform TEXT NOT NULL
        CHECK (platform IN ('website', 'android', 'ios')),
    ui_control_type TEXT NOT NULL
        CHECK (ui_control_type IN ('toggle', 'range_slider', 'checkbox_list', 'dropdown', 'radio', 'stepper')),
    category_id TEXT,
    is_present BOOLEAN NOT NULL DEFAULT TRUE,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ui_observations_lookup
    ON ui_observations (filter_id, platform);

-- 14. Price Bands: reference table for non-equi joins
CREATE TABLE IF NOT EXISTS price_bands (
    band_id TEXT PRIMARY KEY,
    band_name TEXT NOT NULL,
    min_price NUMERIC(10,2) NOT NULL,
    max_price NUMERIC(10,2) NOT NULL,
    currency CHAR(3) NOT NULL DEFAULT 'USD',
    CHECK (max_price > min_price)
);

-- 15. Filter Aliases: canonical synonym mappings for self-joins and normalization
CREATE TABLE IF NOT EXISTS filter_aliases (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    alias_name TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    filter_id TEXT NOT NULL,
    scope_category_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_filter_aliases_lookup
    ON filter_aliases (LOWER(alias_name));

-- 16. Category Filter Map: category-specific filter applicability
CREATE TABLE IF NOT EXISTS category_filter_map (
    category_id TEXT NOT NULL,
    filter_id TEXT NOT NULL,
    is_applicable BOOLEAN NOT NULL DEFAULT TRUE,
    mandatory BOOLEAN NOT NULL DEFAULT FALSE,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (category_id, filter_id)
);

-- 17. Filter Registry View: unified canonical filter view
CREATE OR REPLACE VIEW filter_registry AS
SELECT
    fd.id,
    fd.filter_id,
    fd.canonical_name,
    fd.filter_id AS source_name,
    fd.filter_type AS filter_family,
    'global' AS scope_type,
    NULL::TEXT AS category_id,
    fd.value_type,
    fd.description,
    CASE WHEN fd.filter_id = 'price' THEN 'priceCurrency' ELSE NULL END AS depends_on
FROM filter_definitions fd;


