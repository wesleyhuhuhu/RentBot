# RentBot — Santa Barbara rental finder

Every 6 hours (12 AM, 6 AM, 12 PM, 6 PM), RentBot searches six sites for places in
**Santa Barbara, Goleta, Isla Vista, Carpinteria and Montecito** that cost **$3,000 or less**.
It asks landlords about a 4-month or month-to-month lease, and puts everything on a dashboard
you can use from your phone anywhere.

```
 your PC (searches, sends email)  <── syncs every minute ──>  Supabase  <──  phone dashboard (GitHub Pages)
```

- **The PC** does the searching (it needs your Facebook sign-in), keeps the full database, and sends email
  from your Gmail. Your Gmail password and the Supabase secret key never leave it.
- **Supabase** (project "RentBot") holds a copy of the listings and messages, behind a login.
- **The phone dashboard** is a page on GitHub Pages. Everything you do there reaches the PC within a minute:
  Save/Maybe/Dismiss, notes, editing a message, tapping **Send email** (the PC sends it), and **Search now**.

| Source | What it covers | Notes |
|---|---|---|
| Craigslist | apartments, **sublets/temporary**, rooms | 13 mi around 93101 (reaches Goleta and Carpinteria, not Ventura or Santa Ynez). Reveals the anonymous reply email. |
| Facebook Marketplace | property rentals | You sign in once in the bot's browser (`login.bat`). |
| Furnished Finder | furnished monthly rentals | Mid-term stays by design, so they already fit a stay through May 7. |
| Rent.com | apartments | |
| Apartments.com | apartments | Shows lease length on the card, e.g. "12 Month Lease". |
| Zillow | rentals | Strong bot protection. If it blocks a run, Zillow is skipped and the dashboard says so. |

## Asking about a short lease

Each new listing is opened once so RentBot can read its lease terms. Each listing then gets a lease badge:
🟢 month-to-month / short-term / sublet (no message needed), 🟡 6-month (no message),
🔴 over 6 months or ⚪ not stated (**RentBot asks**).

- **Listings with an email address** (Craigslist relay, many managers): the question is **sent automatically**
  from your Gmail, up to 15 per run. It never emails the same address twice or a listing you dismissed.
- **Facebook, Zillow, Apartments.com, Rent.com**: these sites flag automated messages, so the message is written
  for you in **Messages**. Tap **Copy message & open listing**, paste it, send it, then tap **Mark as sent**.

Edit the message in `config.toml` → `[inquiry] template`.

---

## Setup on your Windows PC

### 1. Install
1. Unzip to `C:\Users\<you>\source\RentBot`. Don't use the Desktop or OneDrive, which would sync the database while it's in use.
2. Check `py -3 --version` is **3.11+**. Anaconda's Python may be older; if so, install 3.12 from python.org.
   Make sure Google Chrome is installed.
3. Double-click **`setup.bat`**.

### 2. Email (Gmail app password)
Google Account → Security → 2-Step Verification → **App passwords** → create "RentBot". Then:
```
setx RENTBOT_SMTP_PASSWORD "abcd efgh ijkl mnop"
```

### 3. Supabase secret key (for syncing)
Supabase → project **RentBot** → Project Settings → **API Keys** → copy the **secret** key (`sb_secret_…`). Then:
```
setx RENTBOT_SUPABASE_KEY "sb_secret_..."
```
This key can do anything in the database. Keep it only in this environment variable: not in a file, not on GitHub.
Open a **new** terminal after both `setx` commands.

### 4. `config.toml`
Set `your_name` (and optional `your_phone`, `move_in_text`) under `[inquiry]`. Put your Gmail address in
`username`, `from_addr` and `digest_to` under `[email]`. `[cloud]` is already filled in.

### 5. Your dashboard login
1. Supabase → **Authentication → Users → Add user → Create new user**: your email and a password,
   with **Auto Confirm User** ticked.
2. Supabase → **Authentication → Sign In / Providers**: turn **off** "Allow new users to sign up".
3. Allow that email to see the data. Either ask Claude to do it, or run this in the **SQL Editor**:
   ```sql
   insert into rent_owners (email) values ('you@gmail.com');
   ```
Only emails in `rent_owners` can read or change anything, even if someone else signs up.

### 6. Browser profile
RentBot uses **your own Chrome profile** (`[browser] chrome_user_data_dir`, set to `ChromeTemp`). It starts
Chrome with that profile as a normal window with remote debugging on port 9222, so sites see your regular
browser with your cookies and sign-ins. It closes the window afterwards (scheduled runs open it off-screen).

- **Don't keep that profile open in a normal Chrome window at run times.** Chrome can't open the same profile
  twice, so the run would stop with "Chrome didn't open its debugging port." Your everyday Chrome profile is fine.
- If a Chrome with that profile is already open **with** `--remote-debugging-port=9222` (e.g. from your car
  scraper), RentBot reuses it and leaves it open.
- If the profile folder holds several profiles, set `chrome_profile = "Profile 1"` (whichever one is signed in).

### 7. Facebook sign-in and first search
- **`login.bat`**: sign in to Facebook in the window that opens (and clear any Zillow "press and hold"), then press Enter.
- **`search.bat`**: watch the first run, which takes about 10–20 minutes. Listings appear in Supabase when it finishes.

### 8. Schedule
```
powershell -ExecutionPolicy Bypass -File scripts\install_schedule.ps1
```
This adds **RentBot Search** (every 6h from 12 AM, wakes the PC) and **RentBot Dashboard**, which starts at login.
The Dashboard task also runs the **cloud sync** every minute, so it needs to be running for phone actions to reach the PC.

### 9. Publish the phone dashboard (GitHub Pages)
With the GitHub CLI (`gh auth login` once), from the RentBot folder:
```
git init -b main
git add .
git commit -m "RentBot"
gh repo create RentBot --public --source . --push
gh api -X POST repos/{owner}/RentBot/pages -f "source[branch]=main" -f "source[path]=/docs"
```
Or on github.com: create the repo, push, then **Settings → Pages → Deploy from a branch → main → /docs**.

After a minute it's live at **https://wesleyhuhuhu.github.io/RentBot/**. Open it on your phone, sign in, and
**Add to Home Screen**.

What's public in that repo: the code and `docs/config.js` (project URL + publishable key, meant to be public).
`config.toml`, your data and the browser profile are git-ignored, and the secret key is only in your environment.

---

## Day to day
- New listings arrive in your inbox after each run. The **open the dashboard** link goes to the phone page.
- The dashboard header shows the last search, any blocked sites, and a warning if the PC hasn't checked in
  for 15+ minutes (asleep, off or logged out). Taps still save and are applied when the PC is back.
- The local dashboard at http://localhost:8765 still works on the PC and shows the same data.

## Troubleshooting
- **Phone changes don't reach the PC:** make sure the RentBot Dashboard task is running (Task Scheduler), and check
  `data\rentbot.log` for `cloud sync failed`. Usually the cause is `RENTBOT_SUPABASE_KEY` not set before the task started.
  Sign out and back in to Windows.
- **The page loads but shows no data:** your email isn't in `rent_owners` (step 5.3).
- **Facebook stops returning listings:** run `login.bat` again.
- **A source finds 0 listings:** the site changed its page. Each site is one small file in `rentbot/sources/`.
- **Free Supabase projects pause after a week with no activity.** The PC's sync keeps it active. If you stop using
  RentBot for a while, unpause the project in Supabase.
- **Start over:** delete the `data` folder (local), and in Supabase run `truncate rent_listings cascade;`.

## Ideas for more coverage
Facebook housing groups (UCSB sublets fit Jan–June), UCSB Community Housing listings, HotPads, Zumper/PadMapper.
