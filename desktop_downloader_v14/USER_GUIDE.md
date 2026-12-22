# Smart Downloader 13.0 — User and Test Guide

## What this guide is for

This guide explains the app and its checks in everyday language. For engineering
requirements, see [SOFTWARE_REQUIREMENTS.md](./SOFTWARE_REQUIREMENTS.md). For
step-by-step QA actions and expected results, see
[TEST_CASES.md](./TEST_CASES.md). The full implementation coverage notes are
in [TESTING.md](./TESTING.md).

## What Smart Downloader does

Smart Downloader helps you queue downloads from supported public file and media
links, choose where files are saved, watch progress, pause or cancel work, and
reopen download history later. Depending on your setup, v13 also includes
media playback and additional tools. See the [v13 README](./README.md) and
[setup guide](./SETUP.md) for supported features and requirements.

The app cannot guarantee every site or URL will work. It is not intended to
bypass DRM, sign-in restrictions, paywalls, or other access controls. Download
only material you are allowed to save and follow the source service's terms.

## User stories

| Story | As a user, I want to… | So that… | Acceptance reference |
| --- | --- | --- | --- |
| US-01 | Open the app and receive a clear message if a required dependency or history file has a problem. | I can use the app or know what to fix instead of seeing a silent crash. | TC-1.1–TC-1.9 |
| US-02 | Paste an HTTP or HTTPS link and get a helpful message when it is malformed or unsupported. | I can correct the link before a transfer begins. | TC-2.1–TC-2.6 |
| US-03 | Use URLs containing spaces, non-English characters, or query parameters. | Valid links work without corrupting the request. | TC-2.7–TC-2.10 |
| US-04 | Keep authentication details and saved files safe. | My credentials are not printed in errors and a crafted filename cannot escape my chosen folder. | TC-2.14–TC-2.15 |
| US-05 | See whether a file really completed, including when the connection stops early. | I do not mistake a truncated file for a successful download. | TC-4.1, TC-4.8–TC-4.10, TC-4.14 |
| US-06 | Resume a transfer when the server supports it. | I can continue without corruptly appending data if the server's response changed. | TC-4.2–TC-4.3, TC-4.13–TC-4.14 |
| US-07 | Queue multiple files without the app starting too many at once. | My computer and network remain manageable. | TC-4.15 |
| US-08 | Understand when an external server, network, or device still needs a real-world check. | Test results are honest and I know what has not been certified. | TEST_CASES.md and TESTING.md |
| US-09 | Choose Urdu and navigate common download actions with the keyboard. | I can use the main interface and important actions in my language without relying only on a mouse. | SOFTWARE_REQUIREMENTS.md FR-I18N-01 and FR-A11Y-01 |
| US-10 | Focus the download list or progress status with a shortcut and have the screen reader read the focused control. | I can inspect download state with assistive technology where my OS and Tk build expose it. | SOFTWARE_REQUIREMENTS.md FR-A11Y-02 and FR-A11Y-03 |
| US-11 | Play media in a separate Smart VLC window, seek, change volume/audio track, and enter fullscreen. | Playback is independent of the downloader preview, and fullscreen never hides the video or expands the main app. | TEST_CASES.md PV-1–PV-9 |

## How to read the test results

- **Automated — local** means a test uses temporary files, a database, or app
  objects on the test machine.
- **Automated — mocked** means a test pretends to be a server, operating
  system, or external program. It checks app logic, not the real service.
- **Partial** means only part of a scenario has been tested automatically.
- **Manual — pending** means someone must run that case on the specified
  computer, OS, network, or packaged build and record what happened.
- **Not separately evidenced** means there is no dedicated recorded test for
  that exact scenario yet.

The Urdu translation covers the primary navigation, download actions, queue
headings, key settings, and keyboard help. Some secondary dialogs, technical
option values, and dynamic errors may remain English. Restart the app after
changing the language setting. Shortcut help is available from Settings and
F1. The progress summary and progress bar can receive keyboard focus.
Screen-reader announcements and Urdu text rendering depend on your operating
system, fonts, screen reader, and Tk version; test these directly rather than
assuming every combination behaves the same. The whole window layout is not
automatically mirrored for right-to-left reading.

The current automated v13 suite passes 213 tests. That count does **not**
mean every real-device or environment-specific check passed. In particular,
offline packaged launches, 10,000-row startup time, actual network changes,
sleep/wake behavior, real authentication, long-duration stability, measured
memory/CPU, and real child-process cleanup need their own checks.

The clipboard helper checks the current clipboard periodically and can fill the
URL box; it does not automatically add clipboard URLs to the queue. A rapid
series of copies may be missed.

## Simple check-before-release workflow

1. Read the exact case in [TEST_CASES.md](./TEST_CASES.md).
2. Run automated tests using the command at the top of that document.
3. For a manual case, use a safe test folder and test data; avoid real account
   credentials and personal history.
4. Record the app commit, OS, steps, expected result, actual result, and any
   error in the provided failure report template.
5. Mark a case passed only after observing the expected result on the stated
   setup. If it cannot be run, mark it blocked or not run.
6. Share logs only after removing passwords, tokens, and private URLs.

## Watch a channel or playlist for new videos

Next to **Add download**, **Watch channel…** lets you save a channel or playlist link once
instead of needing to remember to check it and paste in new links by hand. When you add a
watch, the app first reads what's on it right now so it never downloads that existing
back-catalog; from then on it checks again on the interval you choose (hourly, every 6
hours, daily, or weekly) and automatically queues only the videos it hasn't seen there
before, saving them to the folder you picked when you added the watch.

Checks only happen while the app is open; a check that was missed while it was closed
happens once, the next time you open it, rather than trying to make up for lost time.
**Watched** opens the list of everything you're watching, where you can check one right
away with **Check now** or remove it with **Stop watching**. A newly queued video uses
whatever quality, format, and other download settings are currently set in the main form,
the same as pasting in several links at once.

## Throttle downloads at certain times of day

In **Preferences**, next to the shared speed limit, **Speed schedule…** lets you set the
download speed cap automatically by time of day instead of changing it by hand - for
example, a slower cap (or 0, to pause downloads entirely) during work hours, back to full
speed the rest of the time. Add a window with a start time, an end time, and a speed cap;
an end time earlier than the start means the window crosses midnight (22:00 to 06:00, say,
for overnight). Outside every window, the shared speed limit set in Preferences applies
exactly as it always has. Windows can be turned off without deleting them, or removed
entirely, from the same screen. This is time-of-day only - the same every day of the week.

## Choose how downloaded files are named

In **Preferences**, under **Schedule & files**, **Naming pattern…** lets you choose how
downloaded files are named and organized instead of always getting the app's fixed layout
(`playlist folder / title [id]`). Build your own pattern from tokens such as `{title}`,
`{uploader}`, `{upload_date}`, `{resolution}`, `{playlist_title}`, and `{playlist_index}` -
for example, `{uploader}/{upload_date} - {title} [{id}]` saves each video into a folder
named after its channel. A slash in the pattern creates a subfolder. The dialog shows a
live preview of a sample filename as you type, and the file extension is always added
automatically. A pattern can't start with a slash or a drive letter, or contain a `..` or
raw `%` - the app explains why and leaves your saved pattern unchanged if you try. **Reset
to default** restores the original layout.

## Saved Wi-Fi passwords (Windows only)

Under **Tools & utilities**, **Saved Wi-Fi passwords (this computer)...** lists the Wi-Fi networks this computer has already connected to and remembered, and lets you reveal one saved password at a time by selecting the network and pressing **Show**. This only reads what Windows itself has stored; it cannot find the password for a network nobody on this computer has joined, and nothing is sent anywhere. It only works on Windows, because it uses a Windows network tool (`netsh`); on other systems the app tells you this plainly.

## Edit video

Under **Tools & utilities**, **Edit video...** opens a plain editing window of its own (not a copy
of any other video editor's look) with a list of clips you add to it:

- **Trim / cut a clip** — enter a start time and, optionally, an end time (seconds, or `mm:ss` /
  `hh:mm:ss`) and save the piece in between to a new file.
- **Choose the thumbnail frame** — enter a timestamp and save that exact frame as an image, for
  picking your own thumbnail instead of whatever a site or player would show by default.
- **Remove the audio track** — save a silent copy of the clip.
- **Replace the audio track** — swap in audio from a different file; the result is always exactly
  as long as the clip (silence after the new audio ends if it's shorter, cut off at the clip's end
  if it's longer).
- **Merge / join multiple clips** — add several clips to the list, put them in the order you want
  with **Move up** / **Move down**, and merge them into one file.

Every edit runs in the background, so the window (and the rest of the app) stays responsive while
ffmpeg works, even on a long clip or a big merge. Nothing here is uploaded anywhere; every file it
reads and writes stays on this computer.

## Smart Player remembers your audio and subtitle choice

When you switch the audio language or turn subtitles on/off/to a different language in the
embedded Smart Player preview, the app remembers that choice for that exact file (by the track's
name, not its position in the list, since the same file can list its tracks in a different order
between plays). The next time you open the same file in the preview, it switches to the audio
track and subtitle choice you last picked there, instead of always falling back to whatever VLC
would pick on its own. A file you have never changed tracks on still plays with VLC's own default.
If a file changes and no longer has the track you last chose, the app simply leaves the default
alone rather than failing to play. Nothing is sent anywhere; the choice is kept only on this
computer, alongside the app's other saved playback data.

It also remembers the volume level and playback speed you last used for each file in the embedded
preview, the same way. Change the volume slider or pick a different speed from the playback-speed
menu and, the next time you open that same file in the preview, it starts at the volume and speed
you left it at instead of always resetting to whatever the previous file happened to be using. A
file you have never adjusted still starts at whatever volume/speed the preview currently has. This
is scoped to the embedded preview only; the separate Smart VLC window is unaffected.

## Activate a premium license

Open **Settings**, then **Premium**. Press **Copy this computer ID** and send
that ID to the application administrator. The administrator issues a signed
license for that exact computer, expiry date, and selected features. Paste the
license code into **License code** and press **Activate**.

The app checks licenses entirely offline. A license can expire or belong to a
different computer, and activation fails with a plain explanation in both cases.
The license is stored locally in the app's settings database. Use **Remove
license** to deactivate it on that computer. No sign-in, password, or network
license call is required.

When the administrator issues a duration-based license, the timer starts on the
customer's first activation. For example, a 30-day code issued today may start
next month if it is activated then. The app saves the activation date locally,
so the same subscription continues without repeated network checks.
The administrator can also enter a custom amount in minutes, hours, days,
months, or years. This supports exact short tests such as 1 minute or 10 minutes.

## Private administrator dashboard

The application administrator can run a private dashboard on their own computer
or a private server. It keeps customer names, device IDs, signed license codes,
expiry dates, feature entitlements, revocation state, activation counts, and
an audit log in a separate SQLite database. It is separate from the customer's
download history.

On Windows, double-click **Setup Admin Dashboard.bat** once. It asks for an
administrator password, creates the SQLite database and matching Ed25519 signing
keys, and stores the private configuration outside the source repository.
After setup, double-click **Run Admin Dashboard.bat** whenever you want to open
it at `http://127.0.0.1:8091/admin/login`.

The dashboard can add customers, issue or renew licenses for a customer's device
ID, revoke a license, view a signed code, and inspect audit events. Do not place
the private key or the dashboard database in the public repository or desktop
application package. Customer license activation does not require network access.

## Where to get help

For installation and troubleshooting, follow [SETUP.md](./SETUP.md). For
feature details and known limitations, use [README.md](./README.md). When
reporting a problem, include the test ID if the issue occurred while following
the checklist, but do not include private credentials.

## Website data (scrape a page into a file)

1. Click **Website data** in the left menu (or set *Media* to "Website data").
2. Paste any web page link and click **Add download**.
3. Choose how much to read (just this page, the pages after it via "Next", or other pages of the same website), and which files to save: Excel, Word (.docx), CSV, JSON, Markdown and/or SQLite.
4. Click **Get data**. The files are saved in a new folder inside your download folder, named after the site and the time.

What is collected: tables, lists of similar items (products, articles, listings, people), readable text in both semantic elements and common generic content blocks, headings, page details and descriptive metadata, structured data the site embeds (JSON-LD and JSON blobs), links, images and public contact details. Card lists can use a full link title when its visible heading is shortened; two-column specification tables keep their field names and values together. Image discovery includes lazy-loaded attributes, the best available responsive `<picture>`/`srcset` candidate, inline CSS backgrounds, social preview metadata, captions, and JSON-LD image fields. A link that points straight at a JSON or CSV file also works.

Emails and phone numbers can be found in visible text, contact links, metadata, and structured data. Address elements and structured postal-address fields are kept as addresses. Phone values preserve what the site published and include a digit-normalized form for matching; this is not a country-aware E.164 conversion. Each contact includes its evidence source, confidence, nearby context, and source page. Person and organization records can come from JSON-LD, Microdata, metadata, and recognizable repeated people lists. Social-profile and document/media links are categorized without changing the existing internal/external link classification. Likely secret metadata keys (such as CSRF tokens, passwords, and API keys) are intentionally excluded.

**Reusable site profiles:** In the Website data options, save the current crawl settings and custom extraction rules as a profile for that hostname. Profiles are stored in this app's local settings; choose **Apply** to reuse one on that host (with or without `www`). Profiles can also save JavaScript rendering, scroll behavior, selector actions, and which fields scheduled comparisons should monitor. A blank **Monitor fields** entry compares all fields; otherwise enter comma-separated column names such as `Price, Stock`. Row additions and removals remain visible, while changes to other columns are omitted.

When JavaScript mode is enabled, **Wait for CSS selector** waits up to eight seconds for an element before reading the page. **Load-more button selector** can click a matching visible native button up to five times. For safety it only clicks buttons outside forms whose accessible or visible label clearly indicates a “load more” action; links, form buttons, and other controls are not clicked. The button's own site code may still make public network requests, so use this only on a site you trust and are allowed to access. The browser's existing private/local-address protections remain active.

The **Crawl diagnostics** table explains recorded fetch failures, empty pages, low-confidence tables, and crawl limits, with suggested next steps. **Crawl coverage** reports which discovered links were fetched, failed, not attempted, or not checked; it does not make extra requests.

Public RSS and Atom feed links are also read as structured feed items. The results include available titles, links, publication dates, authors, summaries, IDs, and categories; feed title, description, and language are kept with the page details. Feed summaries are converted to readable text, and item links are included in the links export. The normal robots.txt checks and request pacing still apply.

Exports keep page-level information organized alongside extracted records. Excel and CSV include separate Pages, Page details, Headings, Text blocks, Crawl coverage, and Crawl diagnostics tables, along with links and their categories, images and their captions/discovery sources, contacts and their evidence, and people/organizations. SQLite includes the same tables. Markdown and Word reports include readable page content and organized data tables, while JSON preserves the nested page, metadata, contact evidence, entities, structured data, and record details.

Extraction depends on what each public page actually exposes. Phone detection avoids common dates and prices, but a value may still need checking; addresses and entity roles are reported only when their markup or structured fields support them. The scraper does not infer a country code, defeat obfuscation that is not recognized, or bypass a site's access controls.

Limits, honestly:

- It reads the HTML the site sends. Pages that load their content with JavaScript afterwards may give little; the app tells you when that happens.
- It does not sign in, solve CAPTCHAs or get around blocks. If the site blocks automated readers you get a plain message instead.
- It always follows the site's `robots.txt`; there is no setting to turn this off. If a page is disallowed, the app tells you and leaves it alone.
- Between pages it waits a moment so it does not hammer the site (up to 10,000 pages).
- Only collect data you are allowed to use; check the site's terms.
- Choosing to follow "Next" pages works on a `rel="next"` link, a "Next"/"›"/"Load more" link, a
  "Load more" **button** whose own JavaScript fetches the next batch from an address written into
  one of its attributes (followed directly, without running any script), or - for sites that only
  show page numbers (1 2 3 ...) with no such link - the page number right after the one you're on
  in a pagination widget.

If the first page turns out to be an empty shell that only fills in after JavaScript runs, and Edge or Chrome is installed, the app switches to reading through the browser by itself and says so in the notes. You can also tick **Page needs JavaScript** in the Website data window yourself, for pages that only show their content after JavaScript runs (many shops and dashboards). The page is then opened invisibly in the Microsoft Edge or Google Chrome already installed on your computer, and the finished page is read. Nothing extra is installed and the app does not grow; it is slower (several seconds per page). Each page is first requested normally, so the site sees two visits per page; this lets the app report a missing, blocked or redirected page correctly instead of treating it as a good page. It still does not sign in or pass bot checks. For safety, everything the invisible browser loads goes through a checker built into the app: requests to private, local or reserved addresses (your own computer, your router, other devices on your network) are refused, even if the page tries to make them. If that happens the saved notes say how many requests were refused. The site's robots.txt is still respected, and the page keeps the same pauses between pages.

For pages that keep loading more content as you scroll down them (common on social feeds and long product listings) rather than using a "Next" link or button, tick **Also scroll for more content** next to **Page needs JavaScript**. The app then scrolls the invisible browser to the bottom of the page itself, pausing after each scroll for anything that only loads once the page is scrolled this far, and keeps doing this until nothing new appears (or a safety limit is reached) before reading the finished page. Leave it unticked for an ordinary page - it does nothing unless the page actually loads more content on scroll - and leave it off for paginated sites that already work with "Next"/"Load more" links, where it isn't needed.

## Convert files and website documents to Markdown

Under **Tools & utilities**, choose **Convert files to Markdown**, select one or
more local files, then choose a folder for the reports. The app creates a new
`markdown` folder (or a numbered folder if that name is already in use), with
one Markdown file per readable input and a `combined.md` report. Supported
inputs include PDF, DOCX, XLSX, CSV/TSV, JSON/JSONL, HTML/XML, text/Markdown,
common raster images, and ZIP, TAR, RAR, or EPUB archives. Unsupported formats
and files that cannot be read are named in the combined report; a problem with
one item does not prevent other selected files from being converted.

Direct local inputs have no fixed per-file size cap. Large text, CSV, PDF, and
XLSX inputs are processed in chunks or page/row streams where the format allows
it. Website downloads are also streamed, with a limit of 300 assets and 1 GiB
total per scrape. Archives are expanded only in a temporary folder, are never
executed, and are limited to 2,000 entries, two nested archive levels, and
1 GiB of expanded data.

In **Website data**, tick **Convert linked documents and images to Markdown** to
download and convert public linked documents and images alongside the regular
website export. This choice is saved for repeating schedules too. OCR of images
requires the `pytesseract` Python package and the Tesseract OCR application
installed on the computer. If OCR is unavailable, the affected image is
reported in `combined.md`; other files still convert. The application does not
sign in to websites or bypass their robots.txt/access restrictions. RAR files
need a compatible external extraction tool; if one is unavailable, the report
lists the archive as a conversion problem.

### Repeating a scrape

In the Website data window, set **Repeat** to every hour, day or week. After the first run the page is read again on that schedule, each time into a new dated folder, together with a `changes.md` file listing what is new, gone or changed (for example a price) since the previous run. Crawl coverage and diagnostic tables are exported for review but excluded from change comparisons because they describe the crawl run, not the site's content. **Scheduled…** shows the list, lets you run one now or stop it. Repeating only works while the app is open; if it was closed at the due time, the run happens once when you open it again.

### Saving the images and documents too

Tick **Also save the images** and/or **Also save linked documents** in the Website data window. They are saved in `images` and `files` folders next to the data files (up to 300, each under 50 MB, four at a time). Anything that can't be fetched is skipped and counted in the notes. Only save what you are allowed to keep.

### Try a small sample first

Tick **Try a small sample first** to read only the first 10 pages. Use it to check your rules, formats and settings before a big run. A sample is never saved as a repeating job, keeps its own resume file, and is not compared with your full runs in the history, so it cannot get in the way of them.

### Preview before saving

After the page is read, a **What was found** window lists every table with its rows and columns. Click a table to see its first rows, untick the ones you don't want, then **Save selected**. Cancel saves nothing. Repeating jobs skip the preview.

### Pages that answer but have nothing real to say

Some sites answer with a normal "everything's fine" status even when the page itself is a dead end: a "page not found" message dressed up as a real page, an access-denied or "blocked" notice, an anti-bot check screen (the kind that asks you to prove you're human before showing anything), or a near-blank page with no title and almost no text. Left alone, a page like that can slip into your exported files looking like real data. The app checks for this after reading each page and, when it recognises one of these, marks that row's **Soft failure** column in the pages overview (Soft 404, Blocked, Challenge or Empty shell) and explains what it saw in the notes - and does not save any table it may have mistakenly pulled from that page. Pages that genuinely sign you in, or that are just short (a contact page, a single data table with no other text), are not affected; only pages that clearly read like one of the four cases above are flagged.

## Will it fit?

Paste a link and click **Will it fit?** before downloading. The app asks the site what it offers (nothing is downloaded) and shows, for every quality, the size, the time it would take at your recent download speed, and how much disk space would be left. It recommends the best quality that still fits (it keeps about 0.5 GB free), and **Use this quality** fills in the Resolution box for you. Sizes marked ≈ are estimates; for playlists the first video is measured and multiplied by the number of videos. The speed is learned from your recent downloads, so it shows "unknown" until you have downloaded something.

### Smarter crawling of a whole website

When you choose "other pages of the same website", the app now:

- reads the site's **sitemap** (from `robots.txt` or `/sitemap.xml`) and adds pages that nothing links to;
- treats `/page`, `/page/`, `/page?utm_source=…` and `#section` links as **one page**, and removes tracking parameters before asking the site;
- ranks discovered links so product, article, data/table and next-page links are fetched before lower-value utility pages; lower-priority links remain eligible if the crawl has room;
- skips **sorted or filtered views** (`?sort=`, `?filter…`, `?orderby=`), carts, logins, accounts, feeds, and endless-path traps;
- drops a page that says (`rel=canonical`) it is just another address of a page it already read.

Skipped duplicates are listed in the notes. Page limits and delays still apply.

### Many websites at once

In **Website data**, paste several links (or leave the box empty), or click **Many websites…** in the options window. You can type one link per line, separate them with commas or spaces, or load a text/CSV file. Bare names like `example.com` work too, and duplicates are removed.

- Different websites are read at the same time (1–6, default 3). Pages of the *same* website are always read one after another with a pause, so one site is never hammered.
- Each website gets its own folder with the formats you chose, and the batch folder gets `batch-summary.xlsx / .csv / .md` showing, for every link, what was saved or exactly why not.
- A website that fails, is blocked, or asks not to be read (robots.txt) never stops the others. Press **Stop** to finish early; sites already saved are kept.
- Up to 500 links per batch. The same limits apply as for one site: no sign-in, no CAPTCHA solving, no getting around blocks.

If a run is stopped, the app is closed, or the computer shuts down part way, start the same list again with the same options: the app offers to **carry on with the unfinished run**. Sites that were already saved are not read again (they keep their files and appear in the summary as saved earlier); sites that failed or were never reached are tried again. Changing the list or any option starts a fresh run instead.

### Saved images and documents

Besides the files, the app writes `assets.csv` listing each saved file, where it came from, its size and a fingerprint. The same file found under different addresses is saved once. Every download address is checked as public before it is fetched (also after redirects), each file is limited to 50 MB, and one site's images and documents to 1 GB in total.

### Bigger crawls, politely

- Up to **10,000 pages** per website (the time allowance grows with the page limit, up to 3 hours). A stopped or interrupted big job can be resumed and carries on where it left off. The total amount downloaded in one run is limited too (at least 200 MB, and 2 MB for every page you allow, so a 5,000-page run may download about 10 GB). If a run reaches that limit it stops once with a clear note, keeps everything read so far, and carries on from that point when you run it again.
- While a many-page site is being read, a small window shows pages read, pages waiting and pages that could not be read, with **Pause** and **Stop**. Stopping keeps what was already read.
- A page that fails for a passing reason (the site is busy or the connection drops) is tried once more at the end. Pages that still fail are listed in the saved files (a **Failed pages** sheet in Excel, `failed-pages.csv`, a section in the Markdown file, and `failed_pages` in the JSON file) with the reason.
- If the site's `robots.txt` has a **Crawl-delay**, the app waits at least that long between pages (up to 30 s). If the site is slow or answers "too many requests", the app slows down by itself. A note in the results says when this happened.
- A stopped or interrupted crawl saves its place every 10 pages (or 15 seconds) and continues where it left off next time, without reading pages twice.

### Custom rules and confidence

When automatic detection picks the wrong thing, tell the app what you want: in the options window click **Custom rules…**, write one line per column (`Price: .cost`), and click **Test on this page** to see the rows before you scrape. Add `@href` or `@src` to read a link or image address, `items: .card` to get one row per card, and `table: Name` to name the result. **Use only my rules** hides the automatic tables. Rules are also kept for repeating (scheduled) runs. Selectors are what the browser's Inspect panel gives you.

Every table now has a **Confidence** score (0–100%) and a plain reason, shown in the preview window, in the Summary sheet, the Markdown and the JSON. Tables the app is unsure about start unticked in the preview; you can still tick them.

A single Confidence score can look fine while one column you actually need is empty almost every time (a "Phone" column scraped from a page that rarely lists one, say). The Excel export adds a **Field quality** sheet listing every rated table's columns with how many rows are filled in and how many are missing, the JSON export adds a `field_quality` list to each table, and the Markdown report calls out any field missing in 30% or more of rows right under that table's heading.

### Clean the data

With **Clean the data** ticked (the default), each table is tidied before saving:

- extra spaces, invisible characters and leftover `&amp;` codes are removed; `N/A`, `-`, `null` become empty cells, and empty rows/columns are dropped;
- prices like `$1,249.50`, `Rs 1,249` or `1.249,50 €` become **real numbers** (Excel can sum and sort them; JSON gets numbers), with the currency kept in an extra "… currency" column;
- dates like `March 5, 2024` become `2024-03-05` (real dates in Excel). `05/03/2024` is only converted when the column proves whether it is day-first or month-first;
- repeated rows are merged: exact repeats, and rows with the same link (or title) that do not contradict each other (a row missing the price borrows it from the other). Rows with different values are kept apart.

IDs, codes, phone numbers and values like "16 GB" are never turned into numbers. What was changed is listed in the notes. Untick the option to keep the page's original text exactly. Older repeating schedules keep their original (raw) format so their comparisons stay valid.

### What changed since last time, and the SQLite database

- **Every run now compares itself with the previous run** of the same link and the same settings (the app keeps the last 10 in a small hidden file, `.website-history.sqlite`, in your destination folder). The saved-dialog says e.g. "3 new, 1 gone, 2 changed", and a `changes.md` file lists exactly which rows. In many-website batches, the summary gets a "Changes since last run" column. Runs with different settings (for example cleaned and not cleaned) are never compared with each other. If the history file cannot be used, the scrape still works and just skips the comparison. Tip: save the same set of tables each time, otherwise unticked tables show up as "gone".
- **SQLite database (.sqlite)** is a new Save-as choice: one real SQL table per table found (numbers stored as numbers, empty cells as NULL), plus `_tables`, `_columns` (the original column names) and `_site`. Open it with DB Browser for SQLite, Python, Power BI, Excel's data connectors, etc.

### RSS/Atom, Shopify, WooCommerce and WordPress feeds

When **Use public feeds (RSS/Atom, Shopify, WooCommerce, WordPress)** is checked and you choose more than one page, the app looks for same-site RSS/Atom feed declarations in the first page's HTML. It adds the feed's entries as a table and includes their links in the Links table. For detected Shopify, WooCommerce and WordPress sites, it uses the platform's structured public endpoint instead, providing product or post fields that are often absent from RSS (Shopify collection links read only that collection).

Feed requests follow robots.txt and the configured delay. Only same-site RSS/Atom links are auto-discovered; an unavailable or malformed feed leaves the page results intact and adds a note. Untick the feed option to disable feed reads. Older repeating schedules keep page reading so their comparisons stay valid.

### History window and overview page

Click **History…** in the Website data options window. It lists every website you have read (with the same settings), how many times, the last run and what changed. Click a website to see its runs, and a run to see exactly what changed compared with the run before it. **Open overview page** makes `website-history.html` in your destination folder: one self-contained page (no internet needed, works in light and dark mode) with a small trend line of the row count for each website, the latest changes and a link to the files. **Forget this website** removes its history only, never your saved files. The app keeps the latest 30 runs per website.
