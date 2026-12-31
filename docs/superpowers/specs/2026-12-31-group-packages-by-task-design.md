# Group packages by task

Status: approved by the owner, 2026-12-31.

## Rules

- One journey per pull request. Moves only, with no behavior change in the same pull request.
- Web addresses, API and MCP names, CLI commands and database tables keep their names.
- A file keeps its name unless the name no longer says what it does.
- The architecture test's package list changes in each pull request.

## Map

| New package | Moves from |
|---|---|
| screen_a_household | interfaces: pay_conversion_routes, official_next_steps, public_directory_api |
| check_documents | intake (all); interfaces: document_upload_routes, document_workflow_routes, http_document_check_routes; persistence: blob_storage*, repository_document_rules, repository_ingestion_jobs, repository_intake_ops, seed_ingestion_jobs, seed_intake_ops |
| work_a_case | staff_workspace, partners, quality_control, notices (all); interfaces: web_ui_staff_routes; persistence: partner_records, resident_invitations; security: staff_access, staff_principal, tax_consent |
| read_and_change_rules | policy_sources, rules_corpus (all); interfaces: chapter_addresses, navigator_services, chat_*, policy_chat; persistence: published_rules_repository, repository_chapter_lookup, provenance_cache, rules_jawn_*, seed_figure_corrections, seed_chapter_corrections, chapter_text_from_figures, cms_table_exports, current_rows_snapshot |
| decide_eligibility | rules, verification, kernel (all) |
| connect_software | interfaces: http_api, http_routes_extended, api_models, mcp_*, tool_directory; security: mcp_sign_in |
| sign_in_and_access | security: authentication, authorization, claim_bindings, oidc_sign_in |
| stored_records | persistence: repository, repository_models, repository_audit, seed_repository |
| web_app | interfaces: web_ui, web_ui_helpers, site_pages, site_page_routes, brand_*, build_info_routes, robots_routes, request_dates, site_navigation_store, cli, policy_service |

## Order

1. Benefits help: decide_eligibility, screen_a_household, check_documents.
2. Casework: work_a_case, sign_in_and_access.
3. Rules and integrations: read_and_change_rules, connect_software, stored_records, web_app.
