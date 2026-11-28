# Agent 1 architecture: data extraction and Gate 1

Version 0.2.0, 2026-11-17, owner Neil Sachdev. Companion to `prompts/agent1_data_extraction.md`.

## Simple view

```mermaid
flowchart LR
    Q[Query<br/>Vercel page] --> A1[Agent 1<br/>find and clean data]
    A1 --> S[(Supabase<br/>raw_data, kpis)]
    S --> G1{{Gate 1<br/>human check}}
    G1 -->|approve| A2[Agent 2<br/>builds slides]
    G1 -.->|reject: fix data| A1
    G1 -.->|cancel or 2nd reject| X([Run stops])
```

Agent 1 reaches its sources through thin Python tools. Sources, grouped by the question they answer:

| Question | Sources |
|---|---|
| Who is raising money in this sector? | SEC EDGAR Form D, SBIR.gov, Kaggle |
| Is this US sector growing? | Census BFS and BDS, BLS, Data.gov |
| What is the country or macro context? | World Bank, OECD, FRED |
| Nothing credible found? | Exa fallback, gated (see below) |

## Exa fallback

Used only after 2 credible sources fail for a question. Budget: 3 searches and 5 page reads per run, cached 7 days, enforced in code.

```mermaid
flowchart LR
    T{2 credible sources<br/>tried and failed?} -->|no| N[Report the gap<br/>no Exa]
    T -->|yes| E[Exa search<br/>max 3 per run]
    E --> C1[1 Safety screen]
    C1 --> C2[2 Publisher tier<br/>C1, C2, C3]
    C2 --> C3[3 Quote and URL]
    C3 --> C4[4 Corroborate]
    C4 --> C5[5 Recency and fit]
    C5 --> R{{Gate 1: reviewer<br/>ticks each Exa KPI}}
    C1 & C2 & C3 & C5 -.->|fail| X[Rejected source]
```

Exa KPIs are capped at medium confidence (low and "unverified" if corroboration fails). The reviewer sees a separate "Web sourced (Exa)" section with the check results, the quote and link, and the run's Exa cost, and must opt in to each one before Agent 2 runs.

## Gate 1 sequence (detail)

```mermaid
sequenceDiagram
    autonumber
    participant V as Vercel page
    participant O as Orchestrator
    participant A1 as Agent 1
    participant S as Supabase
    participant RV as Reviewer

    V->>S: insert queries (query_id)
    O->>A1: run(query_id, query, attempt=1)
    A1-->>O: AGENT1_OUTPUT JSON
    O->>O: validate schema and source allowlist
    O->>S: raw_data, kpis, agent_runs, approvals gate 1 = awaiting_approval
    Note over O,S: Run stops. Nothing downstream runs.
    RV->>V: review sources, KPIs, notes
    alt Approve
        V->>S: approvals = approved
        O->>O: start Agent 2
    else Reject: fix_data
        V->>S: approvals = rejected, revision_count + 1
        O->>A1: run(attempt=2, reviewer_feedback=comment)
    else Cancel, or 2nd reject
        V->>S: approvals = rejected
        O->>S: run ends and reports
    end
```

## Design decisions

- The LLM never writes to Supabase. It returns JSON. Python validates it and the shared db helper writes it, so "no bad data moves forward" is enforced in code.
- Each tool only reaches its own host, and only sources listed in `allowed_sources` are enabled for a run.
- KPI math runs in a pandas `compute` tool, never in the model's head.
- API keys (Kaggle, Census, FRED, Exa) live in `.env`, never in the prompt or the output.
- Reruns increment `attempt`. Old rows stay so the reviewer can compare. This needs an `attempt` column (open question).
