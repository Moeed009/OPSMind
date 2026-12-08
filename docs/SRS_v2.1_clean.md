<div class="title-page">

<p class="tp-product">OpsMind</p>

<p class="tp-doc">Software Requirements Specification</p>

<p class="tp-sub">AI-Native Operations Platform (SaaS)</p>

<table class="tp-meta">
<tr><th>Version</th><td>2.1</td></tr>
<tr><th>Status</th><td>As-Built (describes the implemented system)</td></tr>
</table>

</div>

<div class="page-break"></div>

# Revision History {.unnumbered}

| Version | Summary of changes |
|---|---|
| **2.0** | Initial as-built SRS covering multi-tenant workspaces, five-role access control, five departments, the visual workflow builder, the workflow (DAG) engine, Hybrid RAG, eight connectors, and Stripe Test Mode billing. |
| **2.1** | Aligned the SRS with the implemented system. (1) Two-layer role-based access control: Company roles (`Owner`, `Admin`, `Member` stored as `viewer`) plus four Department roles (`Admin`, `Builder`, `Reviewer`, `Viewer`). (2) Password-only encrypted invitation completion (`POST /invitations/complete`) and non-destructive member removal. (3) Stripe removed as a department connector (seven department connectors remain; Stripe stays the platform billing provider). (4) Reviewer edit-before-approve and structured `extract_1` card in the Review Inbox. (5) Zoho Books vendor auto-create and Supplier Invoice `vendor_name` / `has_red_flags` extraction. (6) Pro to Advance upgrade through Stripe Checkout with cancellation of the replaced subscription, plus invoice, refund, and webhook tables. (7) In-App Notifications added (`FR-6`). (8) Super Admin Platform Console added (`UC-10`, `FR-7`). (9) Payload encryption and CSRF protection (`NFR-6`). (10) Database schema now 46 modeled tables plus `alembic_version`, with `platform_alerts` and `storage_cleanup_jobs` marked Legacy / Inactive. (11) Warm light/dark theme, `oxlint`, Vitest, and production Docker Compose + Caddy + Nginx deployment. (12) Acceptance criteria `AC-11` to `AC-13` added. |

<div class="page-break"></div>

# Table of Contents {.unnumbered}

1. [Introduction](#sec-1)
2. [Overall Description](#sec-2)
3. [System Architecture](#sec-3)
4. [Use Cases](#sec-4)
5. [Functional Requirements](#sec-5)
6. [AI Features](#sec-6)
7. [Non-Functional Requirements](#sec-7)
8. [Database Design](#sec-8)
9. [UML Diagrams](#sec-9)
10. [Deployment](#sec-10)
11. [Scalability and Usability](#sec-11)
12. [Testing and Acceptance](#sec-12)
13. [Complete System Development Flow](#sec-13)
14. [Glossary](#sec-glossary)

<div class="page-break"></div>

# Purpose of this document {.unnumbered}

OpsMind is a multi-tenant, department-scoped Software-as-a-Service (SaaS) platform. Companies connect their business tools and build no-code AI workflows that carry out office jobs automatically, safely, and with a human in the loop.

This Software Requirements Specification (SRS) describes what OpsMind does and how it is designed and implemented at system level (Version 2.1). It is the single authoritative reference for the database design, the architecture, the implemented code, and the verification tests. Every requirement has a unique ID (`FR-x`, `UC-xx`, `AI-x`, `NFR-x`, `AC-x`) so that it can be traced from design to test.

> **Important:** Company roles and Department roles are two separate layers. The Company role shown in the interface as **Member** is stored in the database as `viewer`. Both labels are used exactly as written throughout this document.

# How to read this SRS {.unnumbered}

| Section | What it contains | Who should read it |
|---|---|---|
| 1. Introduction | Purpose, scope, out-of-scope items, and key terms | Everyone |
| 2. Overall Description | Context diagram, main features, user roles, assumptions | Everyone |
| 3. System Architecture | Layers, components, end-to-end architecture, technology stack | Developers, architects |
| 4. Use Cases | Use case diagram, main user flow, and the step-by-step use cases | Analysts, testers, developers |
| 5. Functional Requirements | All `FR-` requirements with status and flows | Developers, testers, reviewers |
| 6. AI Features | What the AI must and must not do, and how it is checked | Developers, testers, reviewers |
| 7. Non-Functional Requirements | Performance, security, reliability, usability, maintainability | Developers, architects, reviewers |
| 8. Database Design | Entity relationships, tables by module, data safety | Developers, database engineers |
| 9. UML Diagrams | Class, sequence, activity, and state diagrams | Developers, analysts |
| 10. Deployment | Deployment modes and failure handling | Developers, operators |
| 11. Scalability and Usability | Scaling stages and usability features | Architects, product owners |
| 12. Testing and Acceptance | Acceptance criteria (`AC-`) and verification | Testers, reviewers |
| 13. Complete System Development Flow | Implemented modules and the overall system flow | Everyone |
| 14. Glossary | Abbreviations and terms | Everyone |

<div class="page-break"></div>

# 1. Introduction {#sec-1}

This section describes the purpose, scope, and key terms of OpsMind so that readers know what the system covers and what it deliberately leaves out.

## 1.1 Purpose

This document describes what OpsMind does and how it is designed and implemented at a system level (Version 2.1). It serves as the single authoritative reference for database design, architecture, implemented code, and verification tests, with every requirement traceable via unique IDs (`FR-x`, `UC-xx`, `AI-x`, `NFR-x`, `AC-x`).

## 1.2 Scope

### In scope

| # | Area | What is included |
|---|---|---|
| 1 | Accounts, roles, and plans | Sign-up, login, password reset, workspace switching, teams, **two-layer** role-based access control (RBAC) (Company roles: `Owner`, `Admin`, `Member` [DB enum: `viewer`]; Department roles: `Admin`, `Builder`, `Reviewer`, `Viewer`), password-only encrypted invitation completion (`POST /invitations/complete`), Stripe Test Mode subscription plans (`Free (free)`, `Pro (starter)`, `Advance (pro)`), and plan quota enforcement (`HTTP 402`). |
| 2 | Departments | Department-scoped isolation across 5 business departments (Customer Support, Finance, Sales, Legal, Internal Operations) with strict cross-department connector blocking. |
| 3 | Workflow builder | A no-code drag-and-drop visual workflow builder (`@xyflow/react`) with version management (`draft`, `in_review`, `published`, `archived`). |
| 4 | Execution engine | A PostgreSQL-backed custom Python workflow engine based on a directed acyclic graph (DAG) (`dept_executor.py`) supporting human-in-the-loop (HITL) pause/resume, idempotent external actions (`action_logs`), and step-by-step replay. |
| 5 | Review Inbox | A centralized Review Inbox for human approve / **edit-and-approve** / reject decisions on paused workflow runs, with structured extraction review cards (`extract_1`). |
| 6 | AI and Hybrid RAG | Groq/Gemini Model Router with cost caps, structured extraction, classification, grounded Q&A, Microsoft Presidio redaction of personally identifiable information (PII), PostgreSQL full-text search (FTS) with a generalized inverted index (GIN) + `pgvector` hierarchical navigable small world (HNSW) index (Gemini 384-dim), fused via Reciprocal Rank Fusion (RRF) for retrieval-augmented generation (RAG), and built-in eval sets. |
| 7 | Connectors | **7 real Composio/OAuth department connectors**: Gmail (live polling + resolved email display), Slack, HubSpot CRM, Zoho Books (with auto-create vendor), Google Drive, Google Calendar, and Google Sheets. Stripe is used only as the platform billing provider (see `FR-2`), not as a department connector. |
| 8 | Workflow templates | 6 pre-seeded department workflow templates: Support Reply, Supplier Invoice Processing (with Zoho Books + `#finance` Slack), Sales Lead Management (HubSpot CRM), Contract Review, Weekly Report, and Policy Q&A — plus blank custom workflow authoring (e.g., Demo Booking). |
| 9 | Notifications | **In-App Notifications**: Role- and department-scoped notifications with unread count polling and per-user category preferences. |
| 10 | Super Admin Platform Console | (`/platform/*` & `/superadmin/*`): Isolated platform administration with time-based one-time password (TOTP) multi-factor authentication (MFA), session tracking with refresh rotation & replay detection, company lifecycle/limit overrides, user disable/enable, billing/refund oversight, AI kill-switch/usage monitoring, integrations/system health, and security audit logs. |
| 11 | Production deployment | **Production Container Deployment**: Docker Compose + Caddy (automatic Transport Layer Security (TLS)) + Nginx single-page application (SPA) reverse proxy. |

> **Removed:** Stripe as a department workflow connector. Stripe is used only as the platform billing provider (see `FR-2`).

### Out of scope

| # | Item | Status |
|---|---|---|
| 1 | Native mobile applications (iOS / Android). | Out of scope |
| 2 | Self-hosted / on-premise enterprise installers. | Out of scope |
| 3 | Custom large language model (LLM) training or fine-tuning. | Out of scope |
| 4 | Third-party connector marketplace and standalone public Python SDK package. | Out of scope |
| 5 | Live production credit-card billing (Stripe Test Mode Sandbox is active). | Out of scope |
| 6 | Super Admin alerting UI and storage-cleanup UI (the underlying database tables exist but are inactive). | Out of scope |

> **Legacy / Inactive:** The tables `platform_alerts` and `storage_cleanup_jobs` remain in the database schema but no active feature uses them (see Section 8).

## 1.3 Key terms

| Term | Simple meaning |
|---|---|
| **Tenant / Workspace** | One customer organization; all data is isolated via `tenant_id` and PostgreSQL Row-Level Security (RLS). |
| **Department** | An isolated unit inside a tenant (Support, Finance, Sales, Legal, Operations) with its own connectors, workflows, department member roles, and private knowledge docs. |
| **Workflow** | A versioned visual DAG of steps (`Classify`, `Extract`, `Retrieve`, `Agent`, `Condition`, `Approval`, `Action`, `Wait`). |
| **Run** | One execution of a published workflow version triggered by an event, schedule, or manual Run Now. |
| **Connector** | A department-scoped link to an external service (Gmail, Slack, HubSpot, Zoho Books, Google Workspace) via Composio or OAuth 2.0. |
| **Human-in-the-loop (HITL)** | Pausing an automated run until an authorized human reviewer approves (optionally after editing the AI draft) or rejects it. |
| **Review inbox** | The screen where reviewers inspect AI proposals, structured extracted fields, evidence, and confidence, edit drafts if needed, and decide Approve or Reject. |
| **Guardrail** | A deterministic safety rule (Presidio PII redaction, secret masking, schema validation) that protects inputs and outputs. |
| **Idempotency** | Ensuring an external action (email, bill, CRM contact) executes at most once via a unique `idempotency_key` in `action_logs`. |
| **Hybrid RAG** | Combining PostgreSQL Full-Text Search (GIN) and `pgvector` semantic search (HNSW) via Reciprocal Rank Fusion (`rrf_k=60`). |
| **Replay** | Re-executing or inspecting a past run step by step to see inputs, retrieved context, decisions, and action outputs. |
| **Stripe Mode** | Automatic detection of `TEST MODE` (`sk_test_`) vs `LIVE` (`sk_live_`) billing environment. |
| **Super Admin** | An isolated OpsMind platform operator (forbidden by DB triggers from holding tenant memberships) who manages platform health, companies, users, billing oversight, and AI controls via `/platform/*`. |

<div class="page-break"></div>

# 2. Overall Description {#sec-2}

This section describes the context in which OpsMind operates, its main features, its user roles, and the assumptions it relies on, so that readers understand who and what interacts with the system.

## 2.1 Context diagram (DFD Level 0)

The diagram shows OpsMind as one system and the people and external services that exchange data with it.

```mermaid
flowchart LR
    U["Company Users\n(Company: Owner, Admin, Member\nDept: Admin, Builder, Reviewer, Viewer)"]
    SA["Platform Super Admin\n(/platform/* · TOTP MFA)"]
    OPS(("0\nOpsMind\nAI-Native Operations\nPlatform"))
    EXT["External Services\n(via Composio / OAuth)\nGmail · Slack · HubSpot\nZoho Books · Google Workspace"]
    LLM["LLM Providers\n(Groq & Google Gemini)"]
    PAY["Payment Provider\n(Stripe Test Mode)"]

    U -->|"workflow designs, approvals,\nnotifications, dashboard requests"| OPS
    OPS -->|"results, review tasks,\nnotifications, reports"| U
    SA -->|"MFA auth, company/user/AI/billing\nplatform controls"| OPS
    OPS -->|"platform metrics, security logs,\nbilling & health status"| SA
    OPS -->|"actions: Gmail, Slack, HubSpot,\nZoho Books, Google Workspace"| EXT
    EXT -->|"polled events, history,\nsynced docs"| OPS
    OPS -->|"PII-redacted prompts,\nchunks"| LLM
    LLM -->|"structured JSON, drafts,\n384-dim embeddings"| OPS
    OPS -->|"checkout & portal\nsession requests"| PAY
    PAY -->|"signed subscription &\ninvoice webhooks"| OPS
```

*Figure 1: Context diagram (DFD Level 0)*

## 2.2 Main features

| # | Feature | Description |
|---|---|---|
| 1 | **Visual no-code workflow builder** | Companies design and version AI workflows visually using React Flow (`@xyflow/react`) without writing code. |
| 2 | **Custom DAG execution engine** | Executes dynamic JSON workflow graphs with PostgreSQL state persistence, HITL pause/resume, idempotency, and step-by-step replay. |
| 3 | **7 real department-scoped connectors** | Gmail, Slack, HubSpot, Zoho Books, Google Drive, Google Calendar, and Google Sheets via Composio Managed Auth & OAuth 2.0. Stripe is used solely for platform billing. |
| 4 | **Hybrid RAG Knowledge Hub** | `.pdf`, `.docx`, `.txt`, and `.md` ingestion with Presidio PII scrubbing, Gemini 384-dim embeddings, GIN FTS + `pgvector` HNSW, and RRF ranking. |
| 5 | **Review inbox & guardrails** | Human approval gates for risky/mismatched items with inline draft editing before approval, structured extraction cards, and deterministic PII/token redaction. |
| 6 | **Stripe Test Mode billing & quotas** | Self-serve `Free (free)`, `Pro (starter)`, and `Advance (pro)` plans with usage bars, Stripe Checkout upgrades (including Pro → Advance with replaced-subscription cancellation), Customer Portal, signed webhooks, deleted-customer auto-heal, and `HTTP 402` quota enforcement. |
| 7 | **Two-layer RBAC & In-App Notifications** | Company-level (`Owner`, `Admin`, `Member [viewer]`) and per-department (`Admin`, `Builder`, `Reviewer`, `Viewer`) role isolation, plus role/department-scoped in-app notifications. |
| 8 | **Super Admin Platform Console** | Isolated platform administration with TOTP MFA, session replay detection, tenant lifecycle/quota overrides, billing/refund oversight, AI kill-switch controls, and security audit logs. |

## 2.3 Users and roles

OpsMind has three kinds of roles: Company roles (workspace scope), Department roles (per department), and one Platform role that is isolated from all tenants.

> **Important:** Company **Member** is stored as `viewer` in the database (`memberships.role`). Department **Viewer** is also stored as `viewer` (`department_members.role`), but it is a separate role in a separate layer.

### Company roles (workspace scope)

| Role (UI display) | DB enum value | What they do |
|---|---|---|
| **Company Owner** | `owner` | Automatically assigned upon signup/workspace creation. Manages Stripe billing (`billing.manage`), plans, regions, members, departments, connectors, and all workspace settings. |
| **Company Admin** | `admin` | Invited at company level. Manages members, invitations, department assignments, connectors, policies, audit logs, and has full override access across all departments. |
| **Company Member** | `viewer` | Invited at company level (base workspace access only; cannot access company billing, settings, or connectors unless granted department admin). All operational permissions are granted per department via Department Roles below. |

**Company role permission matrix** (a dash means this SRS does not grant the capability to that role):

| Capability | Company Owner | Company Admin | Company Member |
|---|:---:|:---:|:---:|
| Automatically assigned on signup / workspace creation | ✔ | — | — |
| Manage Stripe billing and plans (`billing.manage`) | ✔ | — | — |
| Manage workspace settings and regions | ✔ | — | — |
| Manage members and invitations | ✔ | ✔ | — |
| Assign members to departments | ✔ | ✔ | — |
| Manage connectors | ✔ | ✔ | — |
| Manage policies and read audit logs | — | ✔ | — |
| Full override access across all departments | ✔ | ✔ | — |
| Operational access inside a department | ✔ (override) | ✔ (override) | Only through an assigned Department role |

### Department roles (assigned per department after joining)

| Department role | DB enum value | What they do inside the assigned department |
|---|---|---|
| **Department Admin** | `admin` | Manages department workflows (publish/pause/resume/delete), department connections, Knowledge Base documents, approvals, run replays, and non-admin member roles within that department. |
| **Department Builder** | `builder` | Designs, tests, edits, runs, and submits department workflows for review; uploads, deletes, and syncs department-private Knowledge Base documents; replays department runs. |
| **Department Reviewer** | `reviewer` | Operates the department Review Inbox: inspects AI proposals/extracted fields/evidence, optionally edits AI drafts, and approves or rejects paused workflow runs. |
| **Department Viewer** | `viewer` | Read-only access to assigned department dashboards, workflows, Knowledge Base, and execution run history. |

**Department role permission matrix:**

| Capability inside the assigned department | Department Admin | Department Builder | Department Reviewer | Department Viewer |
|---|:---:|:---:|:---:|:---:|
| View dashboards, workflows, Knowledge Base, and run history | ✔ | ✔ | ✔ | ✔ |
| Design, test, edit, run, and submit workflows for review | ✔ | ✔ | — | — |
| Publish, pause, resume, and delete workflows | ✔ | — | — | — |
| Manage department connections | ✔ | — | — | — |
| Upload, delete, and sync Knowledge Base documents | ✔ | ✔ | — | — |
| Replay runs | ✔ | ✔ | — | — |
| Inspect AI proposals, edit AI drafts, approve or reject runs | ✔ | — | ✔ | — |
| Manage non-admin member roles in the department | ✔ | — | — | — |

### Platform role (isolated from tenants)

| Platform role | Scope | What they do |
|---|---|---|
| **Super Admin** | `/platform/*` (`platform_admins`) | Operates the isolated OpsMind Platform Console (TOTP MFA required): monitors system health, integrations, AI usage, and Stripe billing/refunds; manages company lifecycle/limit overrides, user disable/enable, AI kill-switches, announcements, and security logs. Forbidden by DB triggers from belonging to any tenant. |

## 2.4 Assumptions

| ID | Assumption |
|---|---|
| **A-1** | Companies have accounts on external tools (Gmail, Slack, HubSpot, Zoho Books, Google Workspace) authorized through Composio or OAuth 2.0. |
| **A-2** | Free/developer tiers of Supabase, Groq, Google Gemini, Composio, and Stripe Sandbox are configured in `backend/.env` (or `.env.production` in Docker deployments). |
| **A-3** | Users access OpsMind through a modern desktop web browser over HTTPS. |
| **A-4** | Local Stripe webhook testing uses the Stripe CLI (`stripe listen`) forwarding signed events to `/api/v1/billing/webhook`. |
| **A-5** | If the Gemini Embedding API is unavailable, Knowledge Hub gracefully falls back to PostgreSQL Full-Text Search (fail-open). |
