---
name: orchestration
description: Full implementation cycle with planning, testing, review, and auto-fixing. Used by the orchestrate mode.
---

# Orchestration Workflow Skill

**Purpose**: Orchestrate complete development cycle — from planning to documentation with automatic error fixing.

## Workflow Architecture

```
Planner → creates plan with tasks
         ↓
For each task:
  Worker → implements task
  Test-Writer → writes tests
  Test-Runner → runs tests & verifies
    ↓ (fail)
  Debugger → fixes bugs → retry Test-Runner (max 3x)
    ↓ (pass)
  Reviewer → checks quality
    ↓ (issues)
  Debugger → improves code → retry Reviewer (max 3x)
    ↓ (OK)
  Move to next task
         ↓
Documenter → creates documentation
```

## Roo Code: Using new_task

All agent calls use the `new_task` tool with the appropriate mode slug:

```
new_task(mode: "planner",        message: "...")
new_task(mode: "worker",         message: "...")
new_task(mode: "test-writer",    message: "...")
new_task(mode: "test-runner",    message: "...")
new_task(mode: "debugger",       message: "...")
new_task(mode: "reviewer",       message: "...")
new_task(mode: "documenter",     message: "...")
```

## How It Works

### Phase 1: Planning

1. Call **planner** with the full task description
2. Planner creates:
   - Workspace: `.roo/workspace/active/orch-{id}/`
   - Plan file: `workspace/plan.md` OR uses user's file
   - Metadata: `progress.json`, `tasks.json`, `links.json`
3. Planner returns orchestration ID

### Phase 2: Load Orchestration

```javascript
config = readJSON(".roo/config.json") || defaultConfig
workspacePath = config.workspace.path

orchestrationId = userInput || findLatestActive()
workspaceDir = `${workspacePath}/active/${orchestrationId}`

progress = readJSON(`${workspaceDir}/progress.json`)
tasksState = readJSON(`${workspaceDir}/tasks.json`)
links = readJSON(`${workspaceDir}/links.json`)

planContent = read(links.plan)
taskIds = extractTaskIds(planContent)
```

### Phase 3: Task Loop

**For EACH task ID from plan:**

**Before starting task:**
```javascript
if (tasksState[taskId]?.status === "completed") continue

tasksState[taskId] = { id: taskId, status: "in-progress", startedAt: now() }
write(`${workspaceDir}/tasks.json`, tasksState)
updateTaskInPlan(links.plan, taskId, "🔄 In Progress")
```

**During task:**

#### Step 1: Implementation
- Call **worker** with current subtask
- Wait for completion, extract what was created

#### Step 2: Test Creation
- Call **test-writer** to write tests for implemented code
- Wait for completion, extract test files

#### Step 3: Linting + Testing + Verification
- Call **test-runner** to verify quality, functionality, and completeness
- **If tests fail or verification incomplete**:
  - Call **debugger** to fix issues
  - Re-run **test-runner**
  - Max 3 retry attempts

#### Step 4: Code Review
- Call **reviewer** to check code quality
- **If reviewer finds problems**:
  - Call **debugger** to improve code
  - Re-run **reviewer**
  - Max 3 retry attempts

**After task complete:**
```javascript
tasksState[taskId] = {
  ...tasksState[taskId],
  status: "completed",
  completedAt: now()
}
write(`${workspaceDir}/tasks.json`, tasksState)
updateTaskInPlan(links.plan, taskId, "✅ Completed")
updateJSON(`${workspaceDir}/progress.json`, {
  tasksCompleted: progress.tasksCompleted + 1,
  currentTask: null
})
```

### Phase 4: Finalization

```javascript
// Call documenter to create final report
callDocumenter({ orchestrationId, planFile: links.plan, tasksState })

// Archive workspace
move(
  `${workspacePath}/active/${orchestrationId}`,
  `${workspacePath}/completed/${orchestrationId}`
)
```

## Important Rules

### Sequential Execution
- Wait for each agent to complete before calling next
- Pass context from previous agent to next
- Track state across the entire workflow

### Error Handling
- Automatic retry with debugger on failures
- **Max 3 retry attempts per stage** (test / review)
- If max attempts reached, report to user and ask for guidance

### Task Limits
- **Recommended max: 10 tasks per orchestration cycle**
- If more than 10 tasks: complete first 10, ask user if should continue
- If approaching context limit: save progress and ask user

### Context Management
- Each agent gets context about what previous agents did
- Debugger gets specific error details to fix
- Documenter gets full picture of all changes

## Retry Logic

```
test-runner → FAIL → debugger → test-runner
  ↓ (max 3 attempts)
  If still failing: report to user

reviewer → PROBLEMS → debugger → reviewer
  ↓ (max 3 attempts)
  If still issues: report to user
```

## Example Tasks

Good for orchestrate:
- Build authentication system
- Create admin dashboard with CRUD
- Implement payment integration
- Migrate database schema
- Refactor major module with tests

Bad for orchestrate (use implement):
- Add one function
- Fix simple bug
- Create single component
- Update one file
