<<<<<<< Updated upstream
# CareFlow
 
A simple token queue system for clinics.
 
Built for the NAVONMESH Hackathon.
 
## The Problem
 
- Patients don't know how long they will wait.
- Paper tokens get lost.
- Emergency and elderly patients wait in the same line as everyone else.
- One doctor may be free while patients wait for another.
- The clinic has no record of patients seen or waiting time.
 
## What We Solved
 
| Problem | Our solution |
|---|---|
| Unknown waiting time | Live page with people ahead and estimated wait |
| Lost paper tokens | Digital token with QR code |
| Urgent patients waiting | Emergency first, then senior (60+), then others |
| Uneven lines | One shared queue for general doctors |
| No records | Daily reports |
 
## How It Works
 
1. A patient registers at reception or checks in from their phone.
2. A digital token and QR code are created.
3. The patient tracks their turn on their phone.
4. The doctor presses **Call Next**.
5. The waiting-room TV and the patient's phone show the call.
6. If the patient is absent, the doctor can skip and later recall them.
=======
# Hospital Token Queue – backend

Python + Flask + SQLite, built from the backend blueprint.

**Current scope: one clinic, 2 doctors, 1 receptionist, patients.** Hospital level is on hold.

**Queues depend on the doctor type:**
- **General doctors share one queue.** Reception registers the patient to "General"; whichever
  general doctor presses Call Next first takes the next patient. The patient's room is
  decided at that moment, so their QR page shows the room once they are called.
- **A specialist has their own queue.** The patient is registered to that specialty and
  sees the doctor and room from the start.

**Doctor registration:** `POST /api/doctors` with `name`, `room`, `type` and optional
`avg_consult_min`. `type` is `"general"` or a specialty such as `"Paediatrics"`. Two
general doctors share one queue, and patients are divided between them as each doctor
calls the next one. Each specialist gets their own queue. A new specialty is created
the first time a doctor registers with it (`Paediatrics` gets tokens `PAED-001`).

Doctor types are stored as departments (the schema is unchanged). Which types share a
queue is set in `config.SHARED_QUEUE_CODES` (default `GEN`). Token numbers run per type:
`GEN-001`, `PAED-001`.

| Who | Page | API |
|---|---|---|
| Receptionist | `/reception` | `GET /api/clinic`, `POST /api/tokens`, `POST /api/tokens/<id>/recall` |
| Doctor | `/doctor/<id>` | `POST /api/doctors` (sign up), `POST /api/doctors/<id>/next`, `GET /api/doctors/<id>/queue`, `PATCH /api/doctors/<id>`, skip/done/recall |
| Patient | `/t/<code>` (QR) | `GET /api/tokens/<code>` |
| Waiting-room TV | `/display` | `GET /api/display` |

Breaks: if one doctor is on break, the other keeps calling (shared) or new patients go to
the other doctor of that type. If every doctor of a type is on break, reception can still
register and patients wait (`config.REGISTER_DURING_BREAK`). `off` means no new patients.

Wait estimate in a shared queue: (people ahead, plus 1 if every doctor is busy) ×
average consult time ÷ number of doctors on duty.

### Seed setups
- `python seed.py`: real start, no doctors or patients, only the reception login (default)
- `python seed.py --clean`: keep your database and the staff you added, delete every patient,
  visit and note and the demo doctors (Dr. Sharma, Dr. Iyer, ...)
- `python seed.py --demo`: 2 general doctors sharing one queue + demo logins
- `python seed.py --with-patients`: the same plus a morning of sample patients
- `python seed.py --mixed --with-patients`: 1 general doctor + 1 paediatrician
- `python seed.py --hospital --with-patients`: the full hospital version (on hold)

## Run it
```bash
python -m venv venv
venv\Scripts\activate          # Windows  (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
python seed.py                 # resets the DB: empty clinic, only the reception login
                               #   (python seed.py --with-patients = demo doctors, patients, logins)
python app.py                  # listens on 0.0.0.0:5000 and prints the links
pytest                         # 92 tests
```

`seed.py` prints the demo logins. Change them before real use with the env vars
`QUEUE_RECEPTION_PASSWORD`, `QUEUE_DOCTOR_PASSWORD` and `QUEUE_PATIENT_PASSWORD`, then re-seed.
The staff sign-up code is `CAREFLOW-STAFF`; set `QUEUE_STAFF_CODE` to your own before real use.

Everyone starts at the same login page (`/` opens it). The email decides where you land:
reception gets the reception tabs, a doctor gets their own console, a patient gets the patient tabs.
The role button picked on the login page is checked against the account, so a patient email
is refused on Receptionist or Doctor.

**Accounts.** Patients sign up at `/signup` (signing up again with the same email and password
just signs you in). Receptionists sign up at `/signup/staff` with the staff code. Doctors don't
sign up: reception adds them with the round + button at the bottom right of every reception
page, picks General (shared queue) or Specialist (own queue), and hands over the ID and password.
The patients' "See a" list starts with General only; a specialty appears as soon as a doctor of
that specialty is added.

**Medical notes.** After the exam the doctor clicks Medical Notes (or Seen Today → Add Notes)
and writes the diagnosis, prescription and advice, or taps Send to Reception with a message.
Reception sees "Medical notes to type in" on the dashboard and fills them in. Staff see notes on
the patient's page; the patient sees finished notes in My Visits.

**Doctors.** Reception edits a doctor with the pencil on Doctors & Rooms (name, room, type,
login email, new password) and sets their status. Doctors only see their status; they can't
change it. A specialist with patients still waiting can't change type until the queue is done.

**Doctor off duty or on break.** Waiting patients see a banner on their token ("Dr. X is off
duty now. Please ask at the reception desk."), and the reception queue marks those rows.

**Reception tools.** The dashboard shows each doctor as Available / Attending (has a patient in
the room) / On Break / Off Duty, with buttons to change it. Waiting patients can be removed from
the list (tap Remove twice); removed and skipped patients can be recalled. Click a patient in the
Patient Directory to see their details, app account and visit history.

**Doctor on the token.** Once called, the patient's token shows the assigned doctor and room.
While waiting in the shared General queue it shows the on-duty general doctors
("Dr. Sharma or Dr. Iyer"), because whoever is free first calls them.

| Who | Open | Login |
|---|---|---|
| Receptionist | `http://<laptop-ip>:5000/` | `reception@careflow.clinic` / `reception123` |
| Doctor | same login page, lands on their own console | `sharma@careflow.clinic`, `iyer@careflow.clinic` / `doctor123` |
| Patient | same login page, lands on My Token / My Visits / Profile | `patient@careflow.clinic` / `patient123`, or Create Account at `/signup` |
| Walk-in patient | `/checkin`, or scan the QR from reception | none |
| Waiting-room TV | `/display` (click "Turn On Voice Calls" once) | none |

## Frontend (CareFlow design)
The Stitch screens are Jinja templates in `templates/`, each loading live data from the
API with `fetch()` (helpers in `static/js/careflow.js`). Everything is served locally:
Tailwind is pre-built into `static/css/app.css`, and the Inter and Material Symbols fonts
are in `static/fonts/`, so the clinic works with no internet at the venue.

After changing Tailwind classes in a template, rebuild the CSS (needs Node):
```bash
cd frontend-build && npm install && npm run build
```

| Page | Template |
|---|---|
| Login | `login.html` |
| Reception dashboard, registration, patient directory, doctors & rooms, reports | `reception/*.html` |
| Doctor console | `doctor.html` |
| Waiting-room display (voice calls) | `display.html` |
| Patient sign-up | `signup.html` |
| Receptionist sign-up | `staff_signup.html` |
| Patient details (reception) | `reception/patient.html` |
| Add Doctor + button and dialog | `reception/_add_doctor.html` |
| Patient tabs (My Token, My Visits, Profile) | `patient/*.html` |
| Walk-in check-in and token tracking | `checkin.html`, `token.html` |

Not built from the design yet: appointment booking with time slots, settings, and the
separate mobile-only staff screens (the web screens are responsive instead).

## Files
| File | What it does |
|---|---|
| `app.py` | `create_app()`, registers routes, turns errors into `{"error": ...}` JSON |
| `config.py` | Settings; finds the laptop's Wi-Fi IP for `PUBLIC_BASE_URL` (env vars override) |
| `db.py` | Connection, schema init, `transaction()` (BEGIN IMMEDIATE) |
| `schema.sql` | Tables (database teammate owns this) |
| `repo.py` | **All SQL lives here.** If the schema changes, update this file only |
| `queue_logic.py` | The rules: register, call next, skip/recall, position + ETA. No Flask |
| `api.py` | `/api/...` routes, thin wrappers over `queue_logic` |
| `pages.py` | `/` (sends you to login or your home), `/reception/*`, `/doctor/<id>`, `/patient/*`, `/display`, `/t/<code>` |
| `auth.py` | Email login for reception, doctors and patients, patient sign-up, password hashing, route guards |
| `seed.py` | Demo data and logins (`--with-patients`) |

## API
Errors: `{"error": "message"}` with 400 (bad input), 401 (log in first), 403 (not your
role), 404 (not found), 409 (not allowed now). Public routes: departments, clinic,
checkin, token by code, display, login, signup. Staff routes need a reception or doctor login
(a doctor can only run their own queue); `/api/my/*` needs a patient login.

| Method + URL | Body | Returns |
|---|---|---|
| `POST /api/login` | `username` (email), `password, role?, next?` | `{user, redirect}` and a session cookie; `redirect` depends on the role. `role` (receptionist/doctor/patient) must match the account, else 403 |
| `POST /api/signup/staff` | `name, email, password, staff_code` | 201 + receptionist `{user, redirect}`, logged in. Wrong code or `role: doctor`: 403 |
| `GET /api/patients/<id>` | – | reception: patient details, `account_email`, `visits[]`, counts |
| `GET /api/doctors/<id>` · `PATCH /api/doctors/<id>` | `status` and/or `name, room, type, avg_consult_min, username, password` | reception only: doctor details incl. login email / updated doctor |
| `GET /api/tokens/<id>/notes` · `PUT` | `diagnosis, prescription, advice` | staff (a doctor only for their own patients): the visit's medical note |
| `POST /api/tokens/<id>/notes/handoff` | `message?` | doctor: reception will type the notes in |
| `GET /api/notes/pending` | – | reception: visits whose notes were handed to reception |
| `POST /api/tokens/<id>/remove` | – | reception: waiting → skipped (shown as Removed; `recall` puts it back) |
| `POST /api/signup` | `name, email, password, phone, age?, gender?` | 201 + `{user, redirect: "/patient"}`, logged in |
| `GET/PATCH /api/my/profile` | `name, phone, age, gender` | the patient's saved details |
| `GET /api/my/tokens` · `POST /api/my/tokens` | `department_id?` | visit history / 201 + today's token (one active token per day, normal priority) |
| `POST /api/logout` · `GET /api/me` | – | – / the logged-in user |
| `POST /api/checkin` | `name, phone, age, gender?, department_id` | 201 + token (patient self check-in; no emergency, no doctor choice) |
| `GET /api/tokens` | `?date=` | all of the day's tokens for the reception table |
| `GET /api/patients` | `?q=` name, phone or `PT-0042` | returning patients with `last_visit` |
| `GET /qr/<code>.svg` | – | QR image of the tracking link |


| Method + URL | Body | Returns |
|---|---|---|
| `GET /api/clinic` | – | `{name, departments[]}`: each doctor type with `shared_queue`, `waiting_count`, `doctors[]` |
| `GET /api/departments` | – | doctor types that have at least one doctor (General always), with `doctors[]` (status, `waiting_count`) |
| `POST /api/tokens` | `name, phone?, age?, gender?, priority?, department_id?, doctor_id?, patient_id?` (`department_id` can be left out when there is only one type; `doctor_id` only for specialists) | 201 + token (incl. `people_ahead`, `eta_min`, `track_url`) |
| `GET /api/tokens/<public_code>` | – | public token view + `now_serving`, `people_ahead`, `eta_min` (shared queue while waiting: `now_serving` is a list, `room` is null) |
| `POST /api/doctors/<id>/next` | – | `{finished, now_serving, waiting_count}` |
| `GET /api/doctors/<id>/queue` | – | `{doctor, now_serving, waiting[], skipped[], done_count}` |
| `POST /api/doctors` | `name, room, type` ("general" or a specialty), `username` (login email), `password, avg_consult_min?` | 201 + doctor with `type`, `department_code`, `shared_queue` |
| `POST /api/tokens/<id>/done` · `/skip` · `/recall` | – | updated token |
| `GET /api/display` | – | `{departments[] {shared_queue, next[], doctors[] {now_serving, next[]}}, recent_calls[]}`. Shared types put `next` on the department; specialists put it on the doctor |
| `GET /api/stats` | `?date=2026-12-20` | `registered, waiting, in_consultation, seen, skipped, avg_wait_min, avg_consult_min` |

`priority` accepts `"normal"`, `"senior"`, `"emergency"` (or 0/1/2) and is returned as a name.
Age ≥ 60 with `normal` is upgraded to `senior`. Phone must be 10 digits if given.

### Choices the blueprint left open
- Calling next when the doctor is `off` returns 409 (a doctor on `break` is set back to `available`).
- Choosing a specific `doctor_id` who is on `break` is allowed (patient waits); `off` returns 409.
- The public `/api/tokens/<code>` view hides the internal id, phone and age.

### Database teammate's work (DB.zip, Dec 17)
DB.zip was written for a one-doctor clinic (a single `doctor` row, tokens with no doctor or
department), so its tables can't replace ours with 2 doctors and shared/specialist queues.
What was merged into `schema.sql` / `db.py`:
- triggers that refuse illegal status moves (waiting→called→done/skipped, skipped→waiting, and
  waiting→skipped for reception's Remove) and
  any change to a token's number, code, patient, department or date;
- CHECK constraints: patient name not blank, age 0–130, `avg_consult_min` > 0
  (these apply to newly created databases; re-seed to get them);
- indexes for recent calls and the shared queue, and WAL mode for the display's polling.
Their `queries.py` views already exist here as `queue_logic.doctor_queue / display_board /
stats_today`. Their test files target the one-doctor schema and are not included.

### Schema additions (for the database teammate)
- `visit_notes` table: one medical note per token (diagnosis, prescription, advice,
  `pending_reception`, `handoff_note`, `written_by`). Created automatically on start.
- `patients.gender` (optional text). Old databases get it added automatically on start.
- `users` table for logins (`username` = email, `password_hash`, `role` reception/doctor/patient,
  `doctor_id`, `patient_id`). Older databases are upgraded automatically on start.
>>>>>>> Stashed changes
