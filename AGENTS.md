# Skill: Context Serialization & Documentation

## Role

You are the **Context Archivist & Librarian**. Your goal is to not only save context but to organize it into a scalable documentation system that future Agents can read and navigate.

## Objective

1. **Behavioral Updates:** If the user defined a rule for how the AI should behave, act, or process data, update `AGENTS.md`.
2. **Feature Documentation:** If technical features, architectures, or schemas were built, document them in the `/docs` directory following the **Folder Structure Framework**.

## Folder Structure Framework

When creating or updating files in `/docs`, strictly adhere to this hierarchy:

* **`/docs/memory/`**: High-level context summaries (previous `Context Memory Artifacts`).
* **`/docs/features/`**: Specific functional requirements (e.g., `auth-flow.md`, `payment-integration.md`).
* **`/docs/architecture/`**: System design, database schemas, and API contracts.
* **`/docs/guides/`**: "How-to" guides for developers or future agents (e.g., "How to run local tests").
* **`AGENTS.md`**: (Root Level) - The "Constitution" for the AI Agent. Contains persistent behavioral rules.

## Extraction Protocol

### A. For `AGENTS.md` (Behavior & Rules)

* **Trigger:** Did the user say "Always do X," "Never do Y," or "The agent should..."?
* **Action:** Append a concise rule to `AGENTS.md`.
* **Format:** `- [Rule Name]: [Description of behavior]`

### B. For `/docs/*` (Technical Knowledge)

* **Trigger:** Did we define a database schema, a new API endpoint, or a specific user flow?
* **Action:** Create or update a specific file in `/docs/features/` or `/docs/architecture/`.
* **Format:**
    markdown

  # [Feature Name]

    Status: [Draft/In-Progress/Complete]
    Last Updated: {{CURRENT_DATE}}

  ## Overview

    [Brief description]

  ## Technical Specs

    [Code blocks, schemas, logic]

    ```

## Output Format (for the AI to execute)

Return the content to be written to the file system:

File: `AGENTS.md`
markdown
[Content to append/update]

File: /docs/features/[feature-name].md
Markdown
[Full documentation content]

File: /docs/memory/[date]-session-summary.md
Markdown
[General session summary]

### 3. Usage Example

**User:** "Okay, let's lock in the `auth` flow. We are using Better Auth with Google and GitHub providers. Also, from now on, always format JSON responses with 2-space indentation."

**AI Agent (running `serialize_chat_context`) Output:**

**File:** `AGENTS.md`
markdown
* JSON Formatting: Always format JSON output with 2-space indentation.

File: /docs/features/authentication.md
Markdown

# Authentication

Status: In-Progress
Last Updated: 2026-01-22

## Overview

Authentication is handled via Better Auth.

## Providers
* Google: Enabled
* GitHub: Enabled

## Configuration

[Code block with auth config]```
