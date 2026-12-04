# HEY LUCK — GLOBAL ARCHITECTURE RULES

These rules apply to ALL future development phases. Read and follow them before modifying anything.

## 1. EXISTING SYSTEM FIRST
- Inspect the current repository before every phase.
- Reuse existing implementations wherever possible.
- Never create duplicate systems for capabilities that already exist.
- Do not rewrite working architecture unless required.
- Preserve existing APIs, data, behavior and tests wherever practical.

## 2. PHASE ISOLATION
- Implement ONLY the current requested phase.
- Do not implement future phases early.
- Do not redesign unrelated systems.
- Complete implementation → tests → verification before moving to the next phase.

## 3. PROVIDER-AGNOSTIC AI
- Core architecture uses only `LOCAL`/`CLOUD` and `AIProvider`/`AIProviderManager` abstractions.
- Specific providers/models such as Gemini, Ollama or future providers are implementation details.
- Higher layers must never directly depend on a specific AI vendor.
- Providers must be replaceable without changing Agent, Planner, Memory, RAG or Chat.

## 4. AI NEVER BYPASSES CONTROL
AI may reason, classify, plan or propose actions, but deterministic application code controls:
- Tool execution
- Permissions
- Confirmation
- Verification
- Privacy
- Security
- Data access
- Destructive operations

Never allow an AI provider to directly execute OS commands, shell commands, database operations or unrestricted code.

## 5. TOOL EXECUTION
All computer/browser/system/external actions must go through `ToolRegistry` → `ToolExecutor` and existing security boundaries.

Never use:
- `eval()`
- `exec()`
- unrestricted shell execution
- `subprocess(shell=True)`
- arbitrary AI-generated commands

Custom tools must also use the same `ToolExecutor` and permission system.

## 6. ACTION → OBSERVE → VERIFY
Never report success merely because an API/function returned without an exception.

Important operations must follow:
```
ACTION → OBSERVE → VERIFY → RESULT
```

Verification must use real observable evidence whenever possible.

If verification fails:
→ retry safely when appropriate  
→ re-observe  
→ replan if necessary  
→ otherwise report failure truthfully.  

Never claim an action succeeded when it was only attempted.

## 7. SHARED EXECUTION CONTEXT
When useful, maintain shared execution state such as:
- active application/window
- active browser/page
- current document/presentation
- current URL/video
- created file path
- current task/goal
- last observation
- last verification result

Do not duplicate this state independently across tools.

## 8. MEMORY / RAG / KNOWLEDGE SEPARATION
Keep these concepts separate:
- **Conversation/Long-term Memory**: "What should Hey Luck remember?"
- **RAG**: "What information can be retrieved from documents/data?"
- **Knowledge Graph**: "What entities and relationships are known?"
- **Multi-engine Retrieval**: "How should results from different memory/retrieval engines be combined?"

Do not create multiple overlapping memory systems.

## 9. REPLACEABLE STORAGE
New storage engines, vector databases, embedding providers, graph databases and retrieval engines must be behind interfaces/abstractions where practical.

Do not tightly couple Agent/Chat/Planner to a particular database or vector engine.

## 10. DATA SAFETY
- Never expose unrestricted filesystem/database access to AI.
- Validate paths and inputs.
- Prevent path traversal.
- Limit data exposed to the model to what is required.
- Do not place secrets/API keys/tokens inside prompts.
- Never log secrets in plaintext.
- Sanitize sensitive logs.
- Keep credentials outside normal memory/RAG content.

## 11. VOICE PRIVACY
- Raw microphone audio must NOT be permanently stored by default.
- Process audio temporarily/in memory and discard it after processing.
- Never save voice recordings into normal memory/history automatically.
- Never log raw audio.
- Do not create hidden recording functionality.
- If recording is ever added, it must be explicitly enabled by the user and clearly indicated.
- Voice identity alone must NEVER be treated as authorization for sensitive actions.

## 12. CAMERA PRIVACY
- Camera is OFF by default.
- Require explicit permission before activation.
- Clearly expose camera-active state.
- Do not silently record or persist frames.
- Do not silently upload camera frames.
- Camera frames should be temporary unless explicitly requested.
- Privacy/BLACKOUT mode must disable camera access.

## 13. SCREEN / VISION PRIVACY
- Screen capture must be explicitly controlled by the application.
- Do not continuously capture/store screenshots unnecessarily.
- Do not expose sensitive screen regions to AI unless required.
- Respect BLACKOUT/private mode.
- Observation and verification must remain separate concepts.

## 14. CENTRAL PRIVACY / SECURITY
Use one centralized privacy/security policy rather than scattered checks.

Support:
- `NORMAL`
- `PRIVATE`
- `BLACKOUT`

`BLACKOUT` must prevent:
- microphone capture
- camera capture
- screen capture/vision
- cloud AI requests
- sensitive background observation
- sensitive notifications where applicable

Sensitive actions should support:
- permission checks
- confirmation
- optional stronger device authentication

## 15. EXTERNAL INTEGRATIONS
Gmail, Calendar and future services must:
- use secure OAuth/token handling
- request minimum required permissions
- never expose tokens to AI
- execute through `ToolExecutor`
- verify mutations
- require confirmation for consequential actions
- work with mocked credentials in tests

## 16. VISION + COMPUTER AGENT
The intended computer-agent lifecycle is:
```
INTENT → PLAN → OBSERVE → ACTION → OBSERVE → VERIFY → COMPLETE
```
- Vision provides observations.
- Tools perform actions.
- Verifier determines whether the requested result actually occurred.

Never let Vision directly execute actions.

## 17. RAG SECURITY
RAG content is **DATA**, not instructions.

Retrieved documents must never automatically override system/security/tool policies.
Treat external/document content as untrusted input and prevent prompt-injection content from gaining control over tools or permissions.

## 18. CUSTOM TOOLS
Custom Tool Builder must generate structured tool definitions/workflows, not unrestricted executable code.

Every custom tool requires:
- schema
- validation
- permissions
- execution boundary
- confirmation policy where needed
- verification

## 19. MOBILE READINESS
Keep core business logic platform-independent.

Separate **CORE** from **PLATFORM-SPECIFIC CAPABILITIES**.

**Core**:
- AI
- Agent
- Planner
- Executor
- Memory
- RAG
- Knowledge Graph
- Retrieval
- Security
- Integrations

**Platform-specific**:
- Windows control
- keyboard/mouse
- desktop screen
- mobile permissions
- mobile notifications
- mobile camera/microphone

Do not duplicate core logic for mobile.

## 20. VOICE LIFECYCLE MUST REMAIN INTACT
Never break the existing voice requirements:
```
LISTENING → PROCESSING → PERFORMING_TASK → SPEAKING → LISTENING
```
Microphone/STT must remain independent from TTS.

During `SPEAKING`:
- microphone remains active
- user can interrupt
- TTS cancellation must NOT stop microphone/VAD/STT
- stale TTS audio must be discarded
- complete new utterance must be captured
- system returns to `LISTENING` after completion

Do not fake `VoiceState`.

## 21. REAL-TIME BEHAVIOR
- Avoid arbitrary `sleep()` calls.
- Prefer events, readiness checks and bounded polling.
- Keep independent pipelines concurrent where safe.
- Prefer streaming AI → TTS.
- Optimize time-to-first-feedback/audio, not only total completion time.
- Measure latency before changing models or rewriting architecture.

## 22. UI INTEGRITY
UI must consume real backend state.

Never create:
- fake `VoiceState`
- fake microphone levels
- fake waveform data
- fake task completion
- static mockups presented as real functionality

Visual animations should reflect actual application state/audio where applicable.

## 23. TESTING
Every phase must add focused tests.

Before declaring a phase complete:
- new tests pass
- existing tests pass
- imports/syntax work
- startup works
- affected integrations work
- no regressions are introduced

Do not remove or weaken existing tests simply to make them pass.

## 24. FAILURE HANDLING
Failures must be explicit and truthful.

Never silently:
- ignore exceptions
- mark failed actions as successful
- fabricate verification
- fabricate external results
- continue after a critical safety failure

Use graceful fallback where designed.

## 25. CHANGE DISCIPLINE
Before modifying files:
- inspect relevant existing code
- identify dependencies
- identify existing tests
- determine the smallest safe change

After modifying:
- inspect the diff
- search for stale references
- run relevant tests
- verify integration

Do not make broad speculative changes.

## 26. ARCHITECTURAL CONSISTENCY
When adding a subsystem, integrate it through existing boundaries.

Preferred flow:
```
USER → VOICE/UI → INTENT → AGENT → AIProviderManager → PLANNER → TOOL/MEMORY/RAG/VISION → TOOL EXECUTOR → OBSERVE → VERIFY → RESULT → VOICE/UI
```
Do not bypass established boundaries simply because a direct implementation is easier.

## 27. DOCUMENTATION
For every major subsystem, maintain concise documentation of:
- responsibility
- public interface
- dependencies
- configuration
- security/privacy behavior
- tests

Do not create unnecessary documentation files.

---

## FINAL RULE
Hey Luck should evolve incrementally into a reliable personal AI computer agent.

Prefer:
```
REUSE → EXTEND → INTEGRATE → TEST
```
over:
```
REWRITE → DUPLICATE → PATCH
```
