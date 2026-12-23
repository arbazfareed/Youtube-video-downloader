# Smart Downloader 14.0 (desktop)

Created by **ArbazFareed (AFJ devops)**.

A cross-platform Python desktop app for public direct file links and public media
URLs supported by [yt-dlp](https://github.com/yt-dlp/yt-dlp). It provides a
concurrent queue, progress, cancellation, pause/resume, selectable media
connection speeds, per-download and shared global bandwidth caps, scheduled
starts, persistent history, optional checksum verification, and resumable direct
downloads when the server supports HTTP range requests. Temporary direct-download
connection failures are retried with exponential backoff while retaining partial
data. Active duplicate URLs are rejected, and the app can warn before repeating
a completed download. Completion notifications and a readable, remembered dark
theme are available. New users can choose recommended settings with one click.

Version 14.0 is a separate copy of Smart Downloader 13.0, with its own source
and local history. Earlier version folders are unchanged. Its GUI is split into
focused modules (`app_ui.py`, `app_theme.py`, `app_preferences.py`,
`app_queue.py`, `app_downloads.py`, `app_media.py`, and `app_events.py`) to
keep responsibilities smaller while preserving existing behavior. The refreshed
three-column workspace puts navigation and tools on the left, the download queue
in the center, and a media preview and file-attributes panel on the right.
The interface keeps its light/dark palettes and high-contrast mode, with a
compact header, grouped download controls, and clear queue actions. Select a
downloaded audio/video task and choose **Play in app**, or choose
**Play in preview** to play the selected video inline in the right-hand preview;
if no video is selected, this action opens a video picker. **Browse local media**
remains available for choosing local audio or video files without adding them
to the download queue. The **Open Smart VLC** action is shown full-width in the
media panel for visibility in translated layouts. The portable Windows ZIP includes VLC's native
playback runtime; source installs and the portable Linux release need the VLC
desktop application installed separately. If in-app playback cannot start,
the app offers to open the file in the system player instead.
**Open in system player** remains available at any time. Theme preferences are
saved.
Version 14.0 inherits v12's in-app BitTorrent downloads for magnet URIs and direct
`.torrent` links, using aria2 as the transfer engine. This is BitTorrent
protocol support, not integration with MediaGet's private application data or
proprietary formats. Install aria2 separately to use torrent links. Peers may
receive pieces from your computer while a torrent download is active.

Version 14.0 retains v12's fixes for finished-row destination updates, direct-file
bandwidth limits before writing each chunk, sanitizes Windows device filenames,
and releases claimed output targets reliably. Its pause/resume event is named
for the resume behavior it signals. The v13 app stores download history
separately from earlier versions. If SQLite reports that this history is
corrupt, v13 preserves the original database in a timestamped `.corrupt.bak`
file, creates a fresh history database, and shows the backup path. A database
that is merely locked is not replaced; the startup error explains the lock.

It cannot download every URL. Sign-in, DRM, paywall, private, and other protected
streams are not supported. Only download content you have permission to save and
follow the source site's terms.

Version 14.0 improves downloads from Facebook and other video sites. In Auto
mode, a link that yt-dlp recognizes as a supported media site is now always sent
to yt-dlp, even when its address ends in a media file extension such as `.mp4`.
If a direct-file attempt receives a web page instead of the file, Auto mode
automatically retries the link with the supported-site downloader instead of
failing; if yt-dlp reports that it does not support a link, Auto mode retries it
as a direct file. Failure messages now explain common causes: a site asking you
to sign in (use browser cookies), private or region-locked media, DRM, and links
that point at a protected media stream instead of the video's page.

Version 14.0 also fixes audio-track switching in Smart VLC and the dashboard
preview. VLC applies track changes asynchronously and a single request can fail
silently, so switching between languages (for example Hindi to English) in an
MKV with several audio tracks could appear to do nothing. The player now
verifies that VLC applied the selected track, repeats the request while the
change is pending, keeps the menu on your chosen language during the switch, and
hides VLC's placeholder "Disable" entry from the audio-track list.

The supported-site option sends public media URLs to yt-dlp. This includes
extractors for services such as YouTube, TikTok, Facebook, and Instagram. In
the installed yt-dlp version, Telegram support is for Telegram public post
video embeds that match its `telegram:embed` extractor; it is not a Telegram
client for private chats or channels. Extractor support is URL-specific and can
change when sites change. No downloader can promise every link or every site.

## Portable releases

The **SmartDownloader14-Windows.zip** and **SmartDownloader14-Linux.zip**
release assets bundle the app, Python, and its Python packages for their named
operating system. Extract the matching ZIP and start its executable; a Python
installation is not required. The Windows ZIP also bundles the VideoLAN VLC
3.0.23 runtime and license notices for in-app media playback. The Linux ZIP
needs the VLC desktop application's native runtime installed separately; see
[SETUP.md](SETUP.md). A Windows executable will not run on Linux, or vice versa.
Linux portable builds target x86-64 distributions with glibc 2.35 or newer.

The same portable executable also supports command-line downloads and the REST
API. In PowerShell, use `.\SmartDownloader14.exe --cli --help` or
`.\SmartDownloader14.exe --api`; in a Linux terminal, use
`./SmartDownloader14 --cli --help` or `./SmartDownloader14 --api`. The ZIP
includes the unpacked browser extension and a `plugins` folder for trusted
additional plugins. Keep the API on localhost unless you configure a strong
token before exposing it to a trusted network.

## Application settings, accessibility, and privacy

The **Settings** window groups speed/checksum, connection, schedule/files, and
general application preferences. The General tab provides language selection
(English, Urdu, Arabic, Spanish, Hindi, and Bangla), larger text, high contrast,
update checks, and local diagnostics. Urdu translations cover the primary
navigation, download controls, queue headings, settings, and keyboard help;
other translated strings are available where listed in the translation catalog.
Untranslated interface, dialog, and error text falls back to English. Restart
the app after changing languages. Urdu labels are translated, but the complete
window layout is not automatically mirrored for right-to-left reading.

Keyboard shortcuts include **Ctrl+,** for Settings, **F1** for Help,
**Ctrl+Enter** to add a download, and **Ctrl+O** to open the selected location.
**Ctrl+L** focuses the link field, **Ctrl+J** focuses the download list,
**Alt+S** focuses the progress status. **Space** toggles Smart VLC playback
while its player is open; otherwise, it pauses/resumes the selected task while
the download list has focus. Tab and Shift+Tab navigate
controls; the queue supports standard arrow-key selection. The progress status
and progress bar can receive keyboard focus for assistive-technology reading.
Larger text and a high-contrast palette are also available. Screen-reader
announcements and Urdu text shaping depend on the operating system, screen
reader, fonts, and Tk version; verify those combinations manually.

The app's many secondary tool windows (Edit video, the Wi-Fi tools, and the
rest) share the same baseline: Escape closes a window, a sensible control
gets keyboard focus as soon as it opens, and each window's status readout
can receive keyboard focus for assistive-technology reading, the same way
the main window's progress status already does.

The **Play in app** action opens a separate, resizable **Smart VLC** window and
leaves the downloader's **Media preview** available. Click **Play in app** again
for the same selected video to pause/resume it. **Browse local media** opens a
video picker and plays the selected video in the dashboard preview immediately.
The preview controls use one compact horizontal bar for play/pause, volume,
elapsed time, seeking, duration, settings, and fullscreen. The slider adjusts
volume; Left/Right seek by 5 seconds and Up/Down change volume by 5%. Settings
contains playback speed, audio tracks, and subtitles. **Available videos** lists
finished videos and active `.part` files found in the selected download folder,
including playlist entries; choosing an item loads it into the preview. An
active partial file may not play until enough media data has been downloaded.
The list refreshes while the selected task is downloading. When subtitle tracks
are available, Settings lets you choose a track or turn subtitles off; if no tracks
are found, it explains that subtitles are unavailable. The **Full screen** action
opens the previewed media in the separate Smart VLC window directly in
fullscreen, rather than fullscreening the small dashboard preview.
Smart VLC's compact bottom controls show play/pause, volume, elapsed and total time, the red/gray seek timeline,
fullscreen, and a **Settings** menu for playback speed (0.5x, 1.0x, 1.5x,
and 2.0x),
audio tracks, and subtitles. A **CC** button appears only when VLC reports
subtitle tracks. In fullscreen, a compact header adds Back, the media title,
and Settings. The timeline shows a thin red played portion and a gray
remainder; hovering reveals a white scrubber and thickens the track. Click or
drag to seek without pausing. While playing, Smart VLC's overlays fade out
after five seconds without pointer, keyboard, or control activity; mouse/key
activity reveals them again, and hovering over or dragging the timeline keeps
them visible. Smart VLC's controls stay visible while paused or while a control
is being used. The dashboard preview keeps its compact controls below the video.
VLC does not expose a reliable buffered-ahead range for this local-file player,
so the timeline does not display a fabricated buffer indicator.
Use **Full screen** or **F11** to expand that same player window; double-clicking
the dashboard preview also opens it full screen. The video stays attached to its
original surface and the main Smart Downloader window remains unchanged. Press
**Escape** or **F11** to return to windowed playback. Closing the player stops
playback and closes only the player window. Actual resolution/codec playback
depends on the media, VLC build, hardware, and display and must be checked with
representative files.

On narrow displays, the main navigation collapses and the Media preview moves
below the downloader workspace so its controls are not cut off horizontally.

For completed local downloads, v13 saves a SHA-256 baseline in download history.
Before opening, playing, editing, or extracting a selected download, the app
checks the file against that baseline and blocks the action if the file changed
or disappeared. Older history entries without a baseline retain their existing
behavior.

Update checks are enabled by default and may be disabled in Settings. A check
contacts this project's GitHub Releases API. The app asks before downloading a
matching Windows or Linux portable ZIP and refuses assets without a valid
published SHA-256 digest or whose downloaded digest does not match. The
verified ZIP is staged in the app's local data folder; replace the portable
files manually to finish updating. This release flow does not silently replace
or restart the running program. Until this repository has a published GitHub
release, update checks report that no release is available; publishing a public
repository or pushing commits alone does not create a release.

Diagnostic recording is **off by default**. If enabled, v13 records only the
event time, component, and error type in a local JSON Lines file; exception
messages, URLs, file paths, and credentials are not recorded. Nothing is sent
automatically. Use **Export local diagnostics** to choose a file to share.

Choose **Statistics** in the sidebar to open the lifetime dashboard. It counts
all saved history rows, including hidden entries, shows completed files,
success rate (completed downloads divided by terminal attempts), failed or
stopped downloads, and a chart of the most common source domains. Active and
queued attempts are excluded from the success-rate denominator.

Downloads, website scans, cloud uploads, and phone/API connections need network
access by nature. ZIP creation/extraction and other local-file operations work
offline. FFmpeg, LibreOffice, and aria2 remain optional external tools for
media conversion, DOCX-to-PDF conversion, and BitTorrent respectively.

## Launch on Windows

1. Install Python 3.10 or newer, including Tcl/Tk and the Python launcher.
2. To enable torrents, install aria2 from PowerShell:

   ```powershell
   winget install --id aria2.aria2 --exact
   ```

3. Double-click **Create Desktop Shortcut.bat** in this folder once. It creates
   the private `.venv`, installs the app packages, and then creates a shortcut
   that opens the GUI without a console window.
4. Double-click **Smart Downloader** on your desktop to open the app. The first
   setup needs internet access and can take several minutes. Later launches
   check dependencies before opening the app. You do not need to open VS Code or
   type a Python command. Startup errors are shown in a message box and recorded
   in `startup-error.log`.

For a no-Python-install option, download the **SmartDownloader14-Windows.zip**
asset from a GitHub Release, extract it, and double-click `SmartDownloader14.exe`.

## Command-line use

From this folder, run a download without opening the desktop window:

```powershell
.\.venv\Scripts\python.exe .\cli.py "https://example.com/file.zip" -o .\downloads --cap 1048576
```

The CLI supports `--source`, `--mode`, `--quality`, `--speed`, `--cap`,
`--checksum`, `--playlist-scope`, `--proxy`, `--cookies`, and repeatable
`--header "Name: value"` options. `--retry-attempts`,
`--retry-base-delay`, and `--retry-max-delay` configure retry attempts and
exponential backoff. It also accepts `--source torrent/magnet` for BitTorrent
links (aria2 must be installed). Custom HTTP headers and browser cookies are
not supported for torrents. A checksum may be specified as `sha256:<hex>` or
`md5:<hex>`. It returns exit code 0 on success, 1 on failure or checksum
mismatch, and 130 when cancelled with Ctrl+C.

For example, supply a site-specific header and retry settings without putting
credentials directly in a shared script:

```powershell
.\.venv\Scripts\python.exe .\cli.py "https://example.com/file.zip" `
  --header "Referer: https://example.com/" `
  --retry-attempts 5 --retry-base-delay 2 --retry-max-delay 20
```

## Optional tools

- **Proxy:** Enter an `http://`, `https://`, `socks5://`, or `socks5h://` proxy
  URL in the Proxy box. Comma-separated proxies rotate across direct-download
  retries and supported-site attempts. For automatic geo-restriction retries,
  label regional exits once in the saved proxy pool, for example
  `US=http://us-proxy.example:8080,GB=socks5h://gb-proxy.example:1080`.
  When yt-dlp reports allowed country codes, matching labelled proxies are tried
  first without a per-video prompt; remaining proxies are fallback candidates.
  Country labels describe your proxy provider's exit region and are not verified
  by the app. yt-dlp's built-in XFF hint is also used, but a hint alone does not
  change your real IP. A working exit in an allowed country may be required.
  SOCKS proxies work through the included Requests SOCKS extra. Torrent downloads
  do not use this proxy field.
- **Browser cookies:** Choose Chrome, Firefox, Edge, or Brave to reuse that
  browser's cookies for a download. Cookies are accessed locally, only when
  explicitly selected. The browser may need to be closed if its cookie database
  is locked. Only download content you are authorized to access.
- **REST API:** Start with `python api.py` or
  `uvicorn api:app --host 127.0.0.1 --port 8765` from this folder, or run
  the matching portable executable with `--api`. The API
  listens on localhost and requires a Bearer token; the generated token is
  printed in the server log. Set `SMART_DOWNLOADER_API_TOKEN` before starting
  to use your own token. Do not expose the API to a network without a strong
  token and network encryption. Endpoints include `POST /jobs`, `GET /jobs`,
  `GET /jobs/{id}`, and `POST /jobs/{id}/cancel|pause|resume`. `POST /jobs`
  accepts a `headers` object and `retry_attempts`, `retry_base_delay`, and
  `retry_max_delay` settings.
- **Browser extension:** Load unpacked from `browser_extension` in Chrome, or
  load `manifest.firefox.json` as a temporary Firefox add-on. Start `launch_api.py`
  and configure the printed API token in the extension popup. Right-click a
  page, link, or media element to queue it. Browser page scripts cannot expose
  every protected or segmented stream; use the supported-site page URL where
  yt-dlp has an extractor.
- **Phone control:** To allow phone access, start the API with
  `SMART_DOWNLOADER_API_HOST=0.0.0.0` and a strong
  `SMART_DOWNLOADER_API_TOKEN`, then use **Show phone QR** in the extension
  popup. The phone and PC must be on the same trusted Wi-Fi network. The QR
  contains a job-only token that expires after 24 hours; it can monitor,
  pause, resume, or cancel that API job, but it does not transfer the download
  to the phone. Keep the API off public networks.
- **Cloud destinations:** Open **More settings** > **Schedule & files**, select
  Amazon S3, Google Drive, or Dropbox, then use **Account setup**. S3 access
  keys and
  provider tokens are stored in the operating system credential store; Google
  Drive uses a local OAuth sign-in, and Dropbox uses its app authorization
  flow. Downloads are staged locally, uploaded after verification/extraction,
  and removed from staging only after upload succeeds. If an upload fails, the
  local copy is retained and its path is shown. Cloud SDKs are installed by the
  launcher from `requirements.txt`. The remote-folder field is an S3 prefix,
  Dropbox path, or Google Drive folder ID.
- **Archive extraction:** Turn on **Auto-extract archives** to extract ZIP, TAR,
  and TGZ files after successful downloads. Extraction rejects unsafe paths and
  links and will not overwrite an existing folder. RAR requires a compatible
  UnRAR tool. Use **Tools & utilities** > **Extract an archive…** to select a
  local archive, or extract the selected queue item. 7z archives are downloaded
  normally but must be extracted manually.
- **Create ZIP archives:** In **Tools & utilities**, choose **Create ZIP from a
  file…** or **Create ZIP from a folder…**. The archive is written beside the
  selected source by default; existing files are only replaced after the save
  dialog confirms it. Folder contents retain their relative paths, and symbolic
  links are skipped. Creating ZIPs and extracting supported archives are local
  operations and work without internet.

For MP3 conversion and merging separate video/audio streams, install FFmpeg:

```powershell
winget install --id Gyan.FFmpeg.Shared --exact
```

## Launch on macOS or Linux

- Install Python 3.10 or newer and its Tkinter package. On Ubuntu/Debian, install
  `python3-tk` and `python3-venv` using the operating-system package manager.
- Install aria2 for torrent downloads: on macOS use `brew install aria2`; on
  Debian/Ubuntu use `sudo apt install aria2`.
- Open this folder in the file manager and run `Run Smart Downloader.command` on
  macOS or `run_smart_downloader.sh` on Linux. If macOS blocks the downloaded
  command file, use the Finder context menu to open it. On Linux, mark the shell
  script as executable in its file properties if prompted.
- The launcher creates a private `.venv` and installs Python packages on its
  first run. FFmpeg is optional for direct files and required for MP3 conversion
  and merging separate video/audio streams.

This is desktop software; it is not an Android or iOS app. A mobile version
would need a separate application and platform-specific packaging.

## Options and behavior

- **Link type:** Auto detects common direct file and torrent URLs, and sends
  links that yt-dlp recognizes as supported media sites to yt-dlp even when
  they look like direct files. Direct file forces a normal HTTP download.
  Supported site passes the URL to yt-dlp. Torrent/magnet accepts a `magnet:`
  URI or a direct HTTP(S) `.torrent` URL and requires aria2. For media
  links from social/video sites, use Auto or Supported site rather than Direct
  file. In Auto mode, a direct-file attempt that receives a web page is retried
  with yt-dlp, and an unsupported link reported by yt-dlp is retried as a
  direct file.
- **Media:** Video, Best audio, or MP3 audio. Best audio downloads the source's
  best audio-only stream without converting its container. MP3 converts audio
  to MP3 and requires FFmpeg. For video, Smart Downloader keeps the best
  source-provided audio track for each language yt-dlp reports. Multiple audio
  languages are packaged in an MKV file with language labels and English set as
  the default when available; a single audio track stays in MP4.
  This cannot create dubbed tracks that the source does not provide, and many
  sites expose only one audio language. Direct-file links are saved as-is.
- **Live streams:** Supported live URLs show **Recording live stream** with
  elapsed recording time instead of an ETA. Pause, resume, and cancel use the
  same queue controls as other downloads. The source must remain available and
  supported by yt-dlp until recording ends.
- **Maximum resolution:** Best available, 8K (4320p), 5K (2880p), 4K (2160p),
  1440p, 1080p, 720p, 480p, 360p, 240p, or 144p. These are height limits. A
  source may not offer the selected resolution; the app chooses the best
  available format under that limit. Best available uses the source's best
  format. Available formats depend on the site and the specific video.
- **Download scope:** Auto downloads one video from a single-video link and the
  list when the URL identifies a playlist. Single video asks yt-dlp to ignore a
  playlist when possible. Entire playlist downloads a list when the URL points
  to one; a regular video URL still only contains one video. Playlist downloads
  are organized in a playlist-named subfolder. If an individual playlist entry
  is unavailable, the downloader skips it and continues with later entries;
  completion reports skipped errors without interrupting the rest of the list.
  YouTube sign-in challenges still require selecting browser cookies for access.
- **Queue:** Up to three downloads run at once. Select a row to cancel it.
- **Premium download productivity:** **Tools & utilities** >
  **Download productivity** manages batch destination presets, safe
  URL/uploader/mode organization rules, saved bandwidth profiles, duplicate
  file rename/skip/replace policy, queue priorities, and SHA-256 integrity
  reports. Cloud destination presets reuse the existing S3, Google Drive, and
  Dropbox setup. These tools require the `download_productivity` license feature.
- **Sidebar navigation:** Filter the queue to **All tasks**, **Downloading**,
  **Completed**, or **Media library**. The main screen keeps the link, save
  folder, common media choices, progress, and queue visible; less common
  controls remain under **Settings** and **More settings**.
- **Website data and reusable templates:** Website data mode extracts readable
  page content and public form labels/choices into the selected formats and
  always respects the site's `robots.txt`. Form exports include field names,
  types, required flags, placeholders, and select choices; submitted/default
  values and password forms are not collected. Word (.docx) reports organize
  page text and extracted tables. Site profiles are matched to a host; reusable
  extraction templates can be applied to other sites. Both save extraction
  rules and related page settings locally. Custom field rules accept ordered
  fallback CSS selectors separated by `||`; selector drift and fallback use are
  called out in crawl diagnostics. Public Shopify, WooCommerce, WordPress,
  Drupal JSON:API, and anonymously accessible Magento REST feeds are used when
  available, with normal page scraping as the fallback. Sample mode lets you
  choose a 10-25 page limit before a full crawl; samples are not repeated or
  compared with full-run history.
- **Advanced data extraction:** Open **Custom rules…** > **Advanced tools** for
  premium reusable selectors and a local rule marketplace. It can discover
  public form fields and likely script/API endpoints without submitting forms
  or making API calls, suggest normalized headers and duplicate rows, and
  compare export snapshots. Cleaning assistance is deterministic and local;
  page data is not sent to an external AI service.
- **Premium platform capabilities:** Batch site processing supports up to
  5,000 sites with resumable progress and combined CSV/XLSX/Markdown summaries.
  The REST API accepts optional team keys configured with
  `SMART_DOWNLOADER_TEAM_KEYS` and reports monthly team usage through
  `GET /usage`. Team keys can enforce monthly job quotas. Custom activation
  durations, scheduled monitoring, alerts, branded reports, advanced extraction,
  OCR, and document workflows use the existing premium feature entitlements.
- **Scheduled website re-checks:** A repeated scrape normally runs only while
  the app is open. On Windows, open **Scheduled…** and enable **Run repeats
  while the app is closed** to register a per-user Task Scheduler job. The
  Windows user must remain signed in; the task checks for due runs every
  minute, saves a new snapshot and change report, and records failures in the
  schedule list and local `site-schedule-runner.log`. No administrator access
  or account password is required. Unattended automation requires the
  `unattended_scheduler` premium feature. Turn the option off to remove the
  task; app-open scheduling continues to work.
- **Market Watch:** For a selected schedule, choose **Market Watch settings** to
  map a product identifier, price, and optional availability field from its latest
  snapshot. Price history is stored locally; target-price crossings and restocks
  use the configured alert channels. **Market Watch dashboard** opens a local HTML
  report with current values and price trends. This feature requires the
  `premium_monitoring` entitlement and does not sign in to sites or bypass blocks.
- **Paid automation alerts and retries:** Open **Scheduled website data** >
  **Alert settings** to configure email/SMTP, Telegram, and WhatsApp (Twilio)
  notifications. The runner retries temporary crawl failures with exponential
  backoff, sends failure alerts after final failure, and sends change alerts
  when a later snapshot differs. Browser rendering and Tesseract OCR remain
  available for pages and linked assets that require them.
- **Professional exports:** Open **Scheduled website data** >
  **Professional reports** to configure a company or customer name, report title,
  subtitle, accent color, footer, logo, white-label mode, and template. The
  report engine produces branded Excel dashboards with charts and table sheets,
  branded DOCX reports, PDF reports, and combined Markdown reports across site
  snapshots. Scheduled runs can attach enabled report formats to email change
  notifications. Professional export generation requires the
  `professional_exports` premium feature.
- **Convert local media to MP3:** Choose **Convert to MP3** in the sidebar,
  select an audio or video file, and choose an `.mp3` destination. The source
  file is preserved. FFmpeg must be installed; conversion runs in the
  background.
- **Document conversion:** Use **Tools & utilities** to convert DOCX to PDF
  or PDF to DOCX. PDF-to-DOCX runs locally with the installed `pdf2docx`
  package. DOCX-to-PDF needs LibreOffice installed on Windows or Linux; the app
  looks for `soffice` on PATH and common installation paths. Conversion runs in
  the background and does not replace an existing file unless you confirm it
  in the save dialog. Scanned PDFs need OCR separately, and complex page
  layouts may not convert perfectly.
- **Premium licensing foundation:** The **Settings > Premium** tab shows the
  license status and this computer's device ID, activates a signed code, and
  removes the local license. Codes are verified offline with an Ed25519
  signature and are bound to one computer; they can use a fixed expiry date or
  a duration that starts on the customer's first activation. They include
  custom minute, hour, day, month, or year durations; 1 minute is supported
  for short testing subscriptions and optional feature entitlements. The named
  license command durations are `--duration 1-month`, `3-month`, `6-month`, or
  `1-year`. The private issuer command is
  `python tools/license_admin.py`; keep its private key outside the source
  repository and never put private keys in packaged app files.
- **License lifecycle:** New installations receive a 14-day free trial. The
  Premium status view shows expiry warnings and offline grace-period status.
  Administrators can transfer or replace a device-bound license for a new
  computer, and the private dashboard shows active licenses, licenses expiring
  within 30 days, and revenue totals by pricing tier.
- **Private license administration dashboard:** On Windows, double-click
  **Setup Admin Dashboard.bat** once. It creates the SQLite database, matching
  Ed25519 signing keys, activation token, and administrator account. Use
  **Run Admin Dashboard.bat** afterward to start it and open the browser. The
  dashboard is available at `http://127.0.0.1:8091/admin/login`. Manual setup
  can use `python tools/setup_admin_dashboard.py` and
  `python tools/run_admin_dashboard.py`.
  The private dashboard manages customers, signed licenses, expiry/renewal,
  revocation, activation counts, and audit records using a separate SQLite
  database. Keep the dashboard on localhost or behind a VPN/HTTPS reverse proxy;
  it is not designed to be publicly exposed. Activation reporting is automatic
  for the local dashboard configuration and remains offline-safe.
- **Convert files to Markdown:** In **Tools & utilities**, select one or more
  PDF, DOCX, XLSX, CSV/TSV, JSON/JSONL, HTML/XML, text/Markdown, or image files,
  or ZIP/TAR/RAR/EPUB archives. The app writes a Markdown file for each readable
  input plus a combined report in a new `markdown` folder. Direct inputs have no
  fixed per-file size cap and are streamed where practical. Archives are never
  executed; extraction is limited to 2,000 entries, two nested archive levels,
  and 1 GiB expanded data. Unsupported files and conversion failures are listed
  in the combined report. Image OCR requires the Python `pytesseract` package
  and the separately installed Tesseract application. RAR files also need a
  compatible external extraction tool. For website data, select **Convert
  linked documents and images to Markdown**; website downloads retain their
  existing 300-file and 1-GiB total safeguards and preserve 256 MiB of free
  disk space. Crawl diagnostics include per-run domain latency, success,
  retry, and block-rate metrics, retained in the history overview for recent
  runs. Slow large-payload throughput and responses trigger adaptive pauses;
  throttling triggers origin-specific cooldowns and bounded request jitter.
- **History:** Use the **History** menu to hide, restore, and clear finished
  downloads without deleting their saved records.
- **Persistent history:** Entries are saved in the app's local
  `SmartDownloader14/history.sqlite3` data folder and restored at startup. Jobs
  that were active or scheduled when the app closed are marked Interrupted;
  they are not silently restarted.
- **Hidden history:** Clear finished and Hide selected hide terminal rows
  without deleting their database records. Select Show hidden to review them
  and Restore selected to return a row to the main history view.
- **Scheduled start:** Enter a local time in `YYYY-MM-DD HH:MM` format to hold a
  job until that time. Leave it blank to start immediately. Scheduled jobs
  start only while the app is running; closing the app stops their timers and
  they appear as Interrupted next time.
- **Bandwidth caps:** Set an individual job cap and an optional global cap
  (Unlimited, 256 KB/s, 512 KB/s, 1 MB/s, 2 MB/s, or 5 MB/s). The global cap is
  shared across app downloads; the per-download cap can further restrict one job.
- **Smart bandwidth work hours:** Open **Speed schedule** and add the 09:00–
  18:00 work-hours preset to apply a 1 MB/s shared limit during work hours.
  Outside that window, the normal shared limit resumes automatically.
- **Byte-fingerprint dedupe:** Completed local downloads with integrity records
  are indexed by SHA-256. For direct-file URLs without proxy, browser-cookie,
  or custom-header settings, a pre-queue warning is shown when a server
  provides an explicit SHA-256 checksum matching an unchanged completed file
  in history. Other servers are checked after download; weak ETag or file-size
  hints are never treated as proof of identical content. Matching completed
  files are reported beside the download details.
- **Premium feature previews:** Free-tier users can open the Premium tab,
  choose a premium feature, and view a static one-click demo without starting
  or installing the premium action.
- **Page change diffs:** Website history compares cached page text and headings
  from the current and previous run, and shows added, removed, and changed page
  counts plus changed text alongside the existing table-change summary. To
  bound history size, each run stores text for up to 200 pages, with up to 4,000
  characters per page.
- **Duplicate detection:** A URL already queued, scheduled, or downloading
  cannot be added again. The app can also ask before repeating a completed
  download; turn off **Warn if already downloaded** in **More settings** >
  **Schedule & files** to skip that confirmation.
- **Notifications and appearance:** The app sends an OS notification when a job
  completes. Use the **Dark mode** switch in the header for a high-contrast
  theme; your choice is saved.
- **Recommended settings:** New users can click **Use recommended** for the
  everyday video settings, then paste a link, choose a folder, and add it.
- **Clipboard and batch links:** Turn on **Auto-fill copied links** to place a
  copied web link into the link box. Choose **Batch...** to paste several links
  (one per line), load them from a `.txt` file, or paste them from the clipboard.
  A single checksum is not applied to a batch.
- **Checksum verification:** In **More settings** > **Speed & checks**, enter
  the expected MD5 or SHA256 digest before
  adding a single-file download, or paste it with a `sha256:` or `md5:` prefix.
  A mismatch marks the job Failed and shows both expected and calculated values.
  Playlist/folder results cannot be verified as a single file.
- **Image gallery and sequences:** Choose **Image gallery** in the Media menu
  and add a public webpage to preview common image links before downloading them.
  Or choose **Sequence...** for a numbered URL pattern such as
  `https://site.example/img_{:03d}.jpg`. Gallery scanning only finds common
  HTML image attributes; it does not bypass sign-in, scripts, or site protections.
- **Image tools:** Right-click a completed image to convert it to PNG, JPEG,
  WebP, or AVIF, or resize it to maximum width and height. Use the **Image
  tools** sidebar button to choose an image from your computer even when it
  was not downloaded by Smart Downloader. The **Image gallery** sidebar button
  selects gallery-scan mode. JPEG conversion
  composites transparent pixels on white. AVIF depends on the Pillow build.
- **EXIF privacy:** Right-click a completed image and choose **Strip EXIF** to
  save a metadata-free copy beside it. The original is kept unchanged; animated
  images are not processed.
- **Thumbnail preview:** Select a completed image row to show a small preview
  alongside the download list. Some image formats may need Pillow codec support.
- **Proxy and cookies:** In **More settings** > **Connection**, set a
  per-download proxy or opt in to cookies from
  Chrome, Firefox, Edge, or Brave. If YouTube asks you to sign in to confirm
  you are not a bot, select the browser where you are signed in, then retry.
  Close that browser first if its cookie database is locked. These options are
  not available for torrents.
- **Custom HTTP headers:** In **More settings** > **Connection**, add one
  `Name: value` header per line. The same headers are used for direct-file
  requests, supported-site downloads, and image-gallery scans. Header values
  are kept in memory and are not written into download history. Requests may
  follow redirects; only use credentials with destinations you trust.
- **Retry policy:** In **More settings** > **Connection**, set 1-20 attempts,
  an initial delay from 0-60 seconds, and a maximum backoff delay up to 300
  seconds. Delays grow exponentially and stop at the configured maximum.
  Values are remembered locally and restored when retrying a saved job. If a
  server replies "too many requests" (HTTP 429) with its own `Retry-After`
  value, that value is used instead whenever it is longer than the computed
  backoff, so the app does not keep hammering a server that is asking it to
  slow down. A dropped connection that is still making real progress (a
  flaky connection that keeps advancing a few bytes between drops) does not
  count against the configured attempt limit the same way a connection that
  makes no progress at all does, so a large file over a poor connection is
  not abandoned while it is still inching along.
- **Archive extraction:** Enable **Auto-extract archives** in **More settings**
  > **Schedule & files** to unpack supported
  archives after download. Extraction uses a separate folder, refuses to
  overwrite existing folders, and blocks path traversal and links.
- **Speed graph:** The chart below the progress summary shows the most recent
  speed samples for the active download; the scale is relative to that job.
- **Plugins:** The `plugins` folder loads non-underscore Python modules that
  expose `register()` with a name and event-handler dictionary. Hooks include
  `on_start(job_id, url)`, `on_progress(job_id, percent)`,
  `on_complete(job_id, filepath)` (the post-download hook),
  `on_error(job_id, error)`, and
  `on_cancel(job_id)`. An `on_complete` handler may return a replacement file
  path. The bundled example lowercases completed filenames; rename its file to
  `_example_plugin.py` to disable it. Portable releases also load custom `.py`
  plugins placed in their adjacent `plugins` folder. Plugins run Python code
  with the same permissions as the app, so install only plugins you trust.
- **Clear finished:** In the **History** menu, hide completed, failed, cancelled,
  and interrupted rows
  without deleting persistent history or downloaded files. Use Show hidden and
  Restore selected to review and unhide old rows.
- **Download speed:** Balanced, Fast, and Maximum use 4, 8, and 16 concurrent
  media fragments respectively for supported yt-dlp downloads. Large direct
  files also use up to that many parallel HTTP range requests when the server
  advertises range support and provides a stable file validator. Incomplete
  ranges are kept separately and can resume on a later attempt. Servers without
  range support, small files, or downloads with a bandwidth cap use the
  sequential direct-file path. More connections can help on some sources, but
  may also trigger throttling; actual speed depends on the source and connection.
- **Delta Sync:** Existing direct files are updated by changed chunks only when
  the server advertises `X-Chunk-Hash-Manifest` on a byte-range response. The
  header points to a JSON manifest with `size`, `chunk_size`, `algorithm`
  (`sha256` or `sha512`), and an ordered `chunks` array of hex digests. The
  server must also support byte-range requests. Every fetched chunk is verified
  before the existing file is atomically replaced. Without this server support,
  downloads use the normal path; ETag or Last-Modified alone is not Delta Sync.
- **Pause/resume:** Select an active or queued row and click **Pause / resume**.
  Pausing retains downloaded partial data. Direct downloads resume
  from the partial file on reconnection when the server supports HTTP ranges;
  media downloads use yt-dlp's continuation support. Torrent jobs are paused
  and resumed through aria2.
- **Recovery:** Temporary network and DNS failures are retried until the
  download is cancelled or connectivity returns; the retry delay grows to a
  maximum of 60 seconds. Parallel direct-file ranges retry independently and
  retain completed range data. Range support is required for resuming partial
  direct files. yt-dlp uses its own fragment and extractor retry handling.
  Interrupted jobs retain their download settings in history and can be
  restarted with **Resume / retry selected** after the app is reopened.
- **Destination:** Choose a save folder and use **Open downloads folder** to
  view it in the system file manager. The download list shows each job's save
  location and transfer details such as file name, size, speed, and ETA when the
  source provides them. The progress bar and status summary show percent,
  current transfer details, and the save folder. Select a row and use **Open
  selected location** to open its saved file or folder. The **Help** button
  explains options inside the app. The footer credits Arbaz Fareed (AFJ DEVOPS).

## Tests

From this folder, run all app, image, proxy, API, cookie, and archive tests:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

See [SETUP.md](./SETUP.md) for system prerequisites, first-time setup, and
troubleshooting. The download engines do not require a separate accelerator
package; direct-file parallel ranges and yt-dlp's media fragment concurrency
are built into the app.
The [behavior checklist](./TESTING.md) records the automated regression
coverage for Sections 1–20, the changes made for issues found, and the
environment-specific checks that still require manual verification. Recent
hardening includes bounded UI progress updates, safe filename truncation,
retries for temporary file locks, and recovery from malformed parallel
download state.
Detailed acceptance requirements are in [SOFTWARE_REQUIREMENTS.md](./SOFTWARE_REQUIREMENTS.md),
case-by-case procedures for startup, URL input, and the download engine are in
[TEST_CASES.md](./TEST_CASES.md), and a plain-language overview with user
stories is in [USER_GUIDE.md](./USER_GUIDE.md).

The v13 implementation covers the supplied priority matrix: shared bandwidth
limits, duplicate detection, notifications, dark mode, checksums, clipboard
watching, batch links, speed graph, image gallery/sequences/conversion/resize/
EXIF/preview, CLI, plugins, per-download proxies, browser cookies, REST API,
auto-extraction, torrents, browser extension, cloud destinations, phone handoff,
live recording, and server-advertised Delta Sync. The test suite includes
coverage for the download engines, images, API/mobile controls, archive
traversal protection, and local ZIP creation.

The platform-routing tests verify that representative public video-site links
are sent through yt-dlp and that the installed Telegram embed extractor
recognizes a public post URL. They do not guarantee that every individual post
is available for download; source availability and permissions still apply.
