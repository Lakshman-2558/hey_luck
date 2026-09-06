# Phase 2 — Lesson 3: User Profile CRUD

## 1. Objective

Implement long-term **user profile** storage so Hey Luck can save identity fields (name, profession, …) in SQLite and read them back after restart.

## 2. Theory

A **profile** is a single canonical identity card — not dozens of duplicate “name” rows.

- `storage` executes SQL  
- `long_term/profile_repository.py` exposes get/update  
- Routes/managers will call the repository later; Gemini still never sees SQL  

Your Lesson 2 note: importance scores — our `memories` table already has `importance`; profile fields are treated as **high importance / pinned** by nature.

“I use Python” → Skills vs “I prefer Python” → Preferences: wording matters. Profile `favourite_language` is for explicit preference/favourite; skills list can live in `memories` category `skills` in a later lesson.

## 3. Architecture

```
Caller (test / future manager)
        │
        ▼
ProfileRepository  (long_term/)
        │
        ▼
storage.database.get_connection()
        │
        ▼
useruser_profile` row id=1
```

## 4–6. Implementation

See:

- `backend/memory/long_term/profile_repository.py`
- `scripts/demo_profile.py` — manual verify without the mic

## 7. Testing

```powershell
python scripts\demo_profile.py
```

## 8. Expected output

Prints saved name and confirms reload from DB.

## 9. Common errors

- Running from wrong directory → DB path missing  
- Forgetting `init_db()` before first use  

## 10. Assignment

1. Run `demo_profile.py`  
2. Change the name in the script to yours, run again, confirm update (not duplicate profile rows)  
3. Reply “Lesson 3 done” with what name is stored
