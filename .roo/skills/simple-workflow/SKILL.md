---
name: simple-workflow
description: Simple implementation workflow — code, test, document. Used by the implement mode.
---

# Simple Workflow Skill

**Purpose**: Run worker → test-writer → test-runner → documenter in sequence for simple tasks.

## How It Works

### Workflow: Code → Write Tests → Lint + Test → Docs

1. **Worker** creates the implementation code
2. **Test-Writer** writes comprehensive tests for the code (auto-detects stack)
3. **Test-Runner** runs linter checks + tests to verify it works
4. **Documenter** creates documentation in configured docs path

All steps visible in the same chat. Each step waits for the previous to complete.

## Roo Code: Using new_task

To invoke each agent, use the `new_task` tool with the mode slug:

```
Step 1 → new_task with mode: "worker"
Step 2 → new_task with mode: "test-writer"
Step 3 → new_task with mode: "test-runner"
Step 4 → new_task with mode: "documenter"
```

Pass context from each step to the next.

## Example Usage

User says: implement a Button component with onClick handler

You should respond:

```
I'll implement this in four steps: code, tests, verify, and document.

### Step 1: Implementation
[Use new_task with mode "worker"]

### Step 2: Test Creation
[After worker finishes, use new_task with mode "test-writer"]

### Step 3: Testing
[After tests are written, use new_task with mode "test-runner"]

### Step 4: Documentation
[After tests pass, use new_task with mode "documenter"]

### Summary
All steps completed!
```

## Code Pattern

```
Step 1: Call worker with task description
  → Wait for result
  → Extract files created

Step 2: Call test-writer
  → "Write tests for: [list from step 1]"
  → Wait for result
  → Extract test files created

Step 3: Call test-runner
  → "Run tests for files: [list from steps 1-2]"
  → Wait for result
  → Check if tests passed
  → If FAILED: call debugger, then retry test-runner (max 3 attempts)

Step 4: Call documenter
  → "Document the implementation: [details from step 1]"
  → Wait for result
  → Compile final summary
```

## Important Rules

1. **Sequential execution**: Wait for each agent to complete before calling the next
2. **Always run all four steps**: worker → test-writer → test-runner → documenter
3. **Pass context forward**: Tell each agent what the previous one did
4. **Auto-fix on failure**: If test-runner fails → call debugger → retry test-runner (max 3 times)

## When NOT to Use

- **Complex tasks**: Use orchestrate mode (includes planning)
- **Multiple subtasks**: Use orchestrate mode for task breakdown
- **Need review**: Use full cycle workflow

## Example Tasks

Good for implement:
- Create a utility function
- Add a React component
- Implement an API endpoint
- Add a new feature to an existing file

Not good for implement (use orchestrate):
- Build entire authentication system
- Refactor multiple modules
- Migrate database schema
- Implement complex feature with multiple interconnected parts
