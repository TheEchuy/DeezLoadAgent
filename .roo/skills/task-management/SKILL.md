---
name: task-management
description: Task tracking and plan management. Used by planner to create plans, by orchestrate mode to track progress, by documenter to create completion reports.
---

# Task Management Skill

**Purpose**: Manage implementation plans, task statuses, and completion reports using a hybrid workspace + documentation approach.

---

## Architecture

### Two-Tier System

**1. Workspace (Temporary) — `.roo/workspace/`**
- Orchestration metadata and state
- Task statuses and progress tracking
- Automatically cleaned up after completion
- ❌ Do NOT commit to git

**2. Documentation (Permanent) — Configurable paths**
- Plans, reports, architecture decisions
- Final documentation for features
- ✅ Commit to git

---

## Configuration

**Read configuration from:** `.roo/config.json`

```javascript
config = readJSON(".roo/config.json")

workspacePath = config.workspace.path          // ".roo/workspace"
docPaths = config.documentation.paths
docEnabled = config.documentation.enabled

// paths.plans = "ai_docs/develop/plans" (or user's custom path)
// paths.reports = "ai_docs/develop/reports"
// enabled.plans = true/false
```

---

## Workspace Structure

```
.roo/workspace/
├── active/
│   └── orch-2026-02-10-15-30-auth/
│       ├── progress.json      ← orchestration metadata
│       ├── tasks.json         ← task statuses
│       ├── links.json         ← references to plan & report files
│       └── plan.md            ← temporary plan (if mode="temporary")
└── completed/
    └── orch-2026-02-10-15-30-auth/
        └── ... (archived after completion)
```

---

## Orchestration ID Format

`orch-{YYYY-MM-DD}-{HH-mm}-{slug}`

Example: `orch-2026-02-10-15-30-auth`

---

## File Formats

### progress.json
```json
{
  "id": "orch-2026-02-10-15-30-auth",
  "name": "Authentication System",
  "status": "active",
  "started": "2026-02-10T15:30:00Z",
  "tasksTotal": 5,
  "tasksCompleted": 0,
  "currentTask": null,
  "mode": "temporary"
}
```

**Status values:** `"ready"` → `"active"` → `"documenting"` → `"completed"`

### tasks.json
```json
{
  "AUTH-001": {
    "id": "AUTH-001",
    "name": "User Model",
    "status": "pending"
  },
  "AUTH-002": {
    "id": "AUTH-002",
    "name": "JWT Utilities",
    "status": "pending",
    "dependencies": ["AUTH-001"]
  }
}
```

**Task status values:** `"pending"` → `"in-progress"` → `"completed"` / `"failed"`

### links.json
```json
{
  "plan": "ai_docs/develop/plans/2026-02-10-auth-system.md",
  "report": null,
  "temporary": false
}
```

---

## Plan File Format

```markdown
# Plan: Authentication System

**Created:** 2026-02-10 15:00
**Orchestration:** orch-2026-02-10-15-30-auth
**Goal:** Implement JWT-based authentication
**Total Tasks:** 5

## Tasks Overview

1. **User Model** → AUTH-001
   - Priority: High
   - Dependencies: None

2. **JWT Utilities** → AUTH-002
   - Priority: High
   - Dependencies: AUTH-001

[... all tasks]

## Dependencies Graph
AUTH-001 → AUTH-002 → AUTH-003

## Progress
- ⏳ AUTH-001: User Model (Pending)
- ⏳ AUTH-002: JWT Utilities (Pending)

## Architecture Decisions
[Technical decisions made]
```

---

## Plan Modes

### Mode A: Temporary (text prompt)

Plan stays in workspace, deleted after completion:
- **File:** `.roo/workspace/active/orch-{id}/plan.md`
- **links.json:** `{ "plan": ".roo/workspace/active/orch-{id}/plan.md", "temporary": true }`

### Mode B: User Task File (user provided @file)

Use and update user's file in-place:
- **File:** `TODO.md` (or whatever user provided)
- **links.json:** `{ "plan": "TODO.md", "temporary": false }`
- **Action:** Update task statuses ⏳→🔄→✅ directly in this file

### Mode C: Documentation Plan (when enabled.plans = true)

Save plan to configured documentation path:
- **File:** `{paths.plans}/YYYY-MM-DD-feature-name.md`
- **links.json:** `{ "plan": "{paths.plans}/YYYY-MM-DD-feature-name.md", "temporary": false }`

---

## Task ID Naming

Use consistent prefixes:
- `AUTH-NNN` — Authentication
- `PAY-NNN` — Payments
- `API-NNN` — API work
- `UI-NNN` — UI components
- `DB-NNN` — Database
- `FEAT-NNN` — General features

---

## Issue Files (for non-critical problems found during review)

Check config before creating:
```javascript
config = readJSON(".roo/config.json")
issuesPath = config.documentation.paths.issues

if (!issuesPath || !config.documentation.enabled.issues) {
  // Just report in chat, don't create file
  return
}
```

If enabled, create:
```
{issuesPath}/ISS-NNN-description.md
```

Format:
```markdown
# Issue: [Short Title]

**ID:** ISS-NNN
**Discovered:** YYYY-MM-DD (during [task])
**Severity:** Low | Medium
**Status:** Open

## Description
[What's the problem]

## Proposed Solution
[How to fix]
```
