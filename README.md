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
