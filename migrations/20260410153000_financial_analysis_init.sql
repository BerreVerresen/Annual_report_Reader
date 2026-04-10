create table if not exists financial_runs (
  run_id text primary key,
  company text not null,
  ticker text not null,
  created_at_utc timestamptz not null,
  benchmark_ticker text null,
  industry_context_ref text null,
  notes text null
);

create table if not exists financial_source_artifacts (
  artifact_id text primary key,
  run_id text not null references financial_runs(run_id) on delete cascade,
  artifact_type text not null,
  source text not null,
  path text not null,
  metadata jsonb not null default '{}'::jsonb
);

create table if not exists financial_document_pages (
  page_record_id text primary key,
  run_id text not null references financial_runs(run_id) on delete cascade,
  page_number integer not null,
  page_type text not null,
  description text not null default '',
  has_financial_data boolean not null default false,
  key_metrics_found jsonb not null default '[]'::jsonb,
  segments_mentioned jsonb not null default '[]'::jsonb,
  extraction_included boolean not null default false,
  metadata jsonb not null default '{}'::jsonb,
  unique (run_id, page_number)
);

create index if not exists idx_financial_document_pages_run on financial_document_pages(run_id, page_number);
create index if not exists idx_financial_document_pages_financial on financial_document_pages(run_id, has_financial_data, extraction_included);

create table if not exists financial_extraction_targets (
  target_id text primary key,
  run_id text not null references financial_runs(run_id) on delete cascade,
  description text not null,
  segment_name text null,
  category text not null,
  complexity text null,
  page_numbers jsonb not null default '[]'::jsonb,
  extract boolean not null default true,
  metadata jsonb not null default '{}'::jsonb
);

create index if not exists idx_financial_extraction_targets_run on financial_extraction_targets(run_id);
create index if not exists idx_financial_extraction_targets_extract on financial_extraction_targets(run_id, extract);

create table if not exists financial_provisional_rows (
  provisional_row_id text primary key,
  run_id text not null references financial_runs(run_id) on delete cascade,
  source text not null,
  company text not null,
  ticker text not null,
  raw_label text not null,
  statement_type text null,
  metric_key text null,
  value double precision null,
  currency text null,
  unit_scale text not null default 'native',
  period_type text not null default 'FY',
  fiscal_year integer null,
  period_end text null,
  basis text null,
  scope text null,
  segment_name text null,
  source_locator jsonb not null default '{}'::jsonb,
  review_status text not null default 'provisional',
  confidence double precision null,
  metadata jsonb not null default '{}'::jsonb
);

create index if not exists idx_financial_provisional_rows_run on financial_provisional_rows(run_id);
create index if not exists idx_financial_provisional_rows_review on financial_provisional_rows(run_id, review_status);
create index if not exists idx_financial_provisional_rows_metric on financial_provisional_rows(ticker, metric_key, fiscal_year, period_type);

create table if not exists financial_facts (
  fact_id text primary key,
  company text not null,
  ticker text not null,
  run_id text not null references financial_runs(run_id) on delete cascade,
  source text not null,
  scope text not null,
  statement_type text not null,
  metric_key text not null,
  raw_label text not null,
  value double precision not null,
  currency text null,
  unit_scale text not null,
  period_type text not null,
  fiscal_year integer null,
  period_end text null,
  basis text not null,
  segment_name text null,
  definition_key text null,
  source_locator jsonb not null default '{}'::jsonb,
  review_status text not null,
  confidence double precision null
);

create index if not exists idx_financial_facts_run on financial_facts(run_id);
create index if not exists idx_financial_facts_metric on financial_facts(ticker, metric_key, fiscal_year, period_type);
create index if not exists idx_financial_facts_scope on financial_facts(ticker, scope, segment_name);

create table if not exists financial_comparisons (
  comparison_id text primary key,
  run_id text not null references financial_runs(run_id) on delete cascade,
  left_fact_id text null references financial_facts(fact_id) on delete set null,
  right_fact_id text null references financial_facts(fact_id) on delete set null,
  decision text not null,
  reason text not null,
  explanation text not null,
  normalized_left_value double precision null,
  normalized_right_value double precision null,
  normalized_delta double precision null,
  normalized_delta_pct double precision null,
  left_summary jsonb not null default '{}'::jsonb,
  right_summary jsonb not null default '{}'::jsonb
);

create index if not exists idx_financial_comparisons_run on financial_comparisons(run_id);
create index if not exists idx_financial_comparisons_reason on financial_comparisons(run_id, reason);

create table if not exists financial_exports (
  export_id text primary key,
  run_id text not null references financial_runs(run_id) on delete cascade,
  export_type text not null,
  path text not null,
  generated_at_utc timestamptz not null,
  metadata jsonb not null default '{}'::jsonb,
  payload jsonb not null default '{}'::jsonb
);

create index if not exists idx_financial_exports_run on financial_exports(run_id, export_type);
