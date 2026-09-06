# Lesson 1 — Git + Project Skeleton

## 1. Objective

Create a professional repository layout and put it under Git so every future change is tracked.

## 2. Theory

**Git** is version control: a timeline of your project. If something breaks, you can compare or roll back. Startups and enterprises treat an uninitialized project as unfinished.

**Folder structure** is architecture made visible. Each folder has one job:

| Path | Responsibility |
|------|----------------|
| `backend/` | FastAPI “brain” (HTTP + Gemini) |
| `frontend/` | CustomTkinter “face/ears/mouth” |
| `docs/lessons/` | Mentorship notes you can revisit |
| `scripts/` | How to launch processes |
| `.env` (later) | Secrets — never committed |

`__init__.py` marks a directory as a Python package so imports like `from backend.core.config import settings` work.

## 3. Architecture

```
Hey Luck/
├── backend/     ← brain
├── frontend/    ← face + ears + mouth
├── docs/        ← teaching artifacts
├── scripts/     ← launchers
└── .gitignore   ← what Git must ignore
```

## 4. Folder Creation

The skeleton matches the Phase 1 plan. Empty packages are intentional — we fill them lesson by lesson (or in this implementation pass, fully).

## 5. Implementation

See the repository root. Key files from this lesson:

- `.gitignore`
- package `__init__.py` files
- this lesson document

## 6. Code Explanation

`.gitignore` lists paths Git should never track: virtualenvs, `__pycache__`, `.env`, IDE junk. Committing secrets or machine-specific folders is a common beginner (and production) failure.

## 7. Testing

```powershell
cd "d:\Hey Luck"
git status
Get-ChildItem -Recurse -Directory | Select-Object FullName
```

## 8. Expected Output

Git reports a repository; folders `backend`, `frontend`, `docs`, `scripts` exist.

## 9. Possible Errors

- `fatal: not a git repository` — you are in the wrong folder; `cd` to project root
- Accidental commit of `.env` later — ensure `.gitignore` includes `.env` before first commit of secrets workflow

## 10. Assignment

1. Run `git status`
2. Pick one folder and explain its single responsibility in one sentence
