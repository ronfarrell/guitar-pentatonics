# Guitar Pentatonics

Paste a YouTube link, get a live fretboard. The app downloads the audio, detects the key and chord changes, and shows you the matching pentatonic scale on a guitar fretboard in real time as the song plays.

**What you get:**
- Detected key and scale displayed on a full fretboard
- Chord-by-chord playback tracker (previous / now / next), with 7ths, sus and diminished chords — or switch to **Simple** for plain triads
- Slow a song down to practice it; the pitch stays the same
- Toggle triads on the fretboard to see chord tones highlighted
- Backing-track mode — strip the vocals (Demucs) and play along with the instrumental
- Per-stem mixer — split into vocals/drums/bass/guitar/piano/other, then set levels, solo or mute any of them
- **Beta:** split the guitar stem further into *rhythm* and *lead* — a heuristic (stereo-panning based, with a mono register fallback), so it's approximate and can bleed
- **Beta:** *Solo notes* — guitar tab written from the recording, chords included, scrolling in time with bar lines while the fretboard lights up. Marks hammer-ons, pull-offs, slides, bends and vibrato where they're clear, and leaves the rest as plain notes. Click a note to jump there. To learn a part, switch it to *Practice*: it plays just the notes at 25–100% speed, steps through them one at a time, and loops a phrase until you have it. *Full sheet* lays the whole tab out as a page that stays still while a cursor moves over it. Strings and frets are the easiest fit, not necessarily what the player used
- Music-reactive visualizer — three styles (Orbit / Spectrum / Ribbon) drawn live from the audio, coloured by the chord under the playhead and pulsing on detected beats
- Customizable fretboard colors (root, triads, scale notes)
- Previously analyzed songs saved and replayable without re-downloading
- Accounts — everyone gets their own library and playlists
- *Tidy up* sorts loose songs into playlists, going by the artist, the title and how the recording sounds. It makes new playlists when a few songs belong together, leaves songs you've filed where they are, never deletes anything, and can be undone. The models are small and run on your machine (the first run downloads about 150 MB). The one that listens, Discogs-EffNet, is licensed for non-commercial use only
- **TV mode** — put the app on a TV and let everyone queue songs and run the show from their phones

---

## Run with Docker (recommended)

Requires [Docker Desktop](https://www.docker.com/products/docker-desktop/) or Docker + Docker Compose.

```bash
git clone <repo-url>
cd guitar-pentatonics
docker compose up --build
```

Open [http://localhost](http://localhost) in your browser.

> The first build takes several minutes — PyTorch is large. Subsequent starts are fast.
> Analyzed audio and video files persist in a Docker volume across restarts.

### Windows: launch as a standalone app

If this repo lives inside WSL (as it does here), you can launch the app straight from the Windows Desktop — no VS Code, no terminal, no browser tab.

This path skips Docker: it runs the backend directly against the project's own `.venv` (so GPU-accelerated Torch/Demucs stay exactly as configured — meaningfully faster than the CPU-only Torch build Docker installs) and opens the app in a chromeless Edge/Chrome window, so it looks and behaves like a real app rather than a page in your browser.

One-time setup:

```bash
# build the frontend once, pointed at the port the launcher uses
cd frontend && VITE_API_BASE_URL=http://localhost:8010 npm run build
```

```powershell
# from Windows PowerShell, once — creates the Desktop shortcuts
powershell -ExecutionPolicy Bypass -File windows\install-shortcuts.ps1
```

That adds **Guitar Pentatonics** and **Stop Guitar Pentatonics** shortcuts to your Desktop. The first launch starts the backend on port 8010 and opens it in its own app window; the stop shortcut shuts the backend down (your saved songs and cache are untouched — they live in `backend/data`). The scripts assume the WSL distro named in `windows/start.bat`/`run_backend.sh` (edit if yours differs — check with `wsl -l -v`) and port 8010 (chosen to avoid colliding with a `--reload` dev server on the default 8000 — change it in `windows/run_backend.sh` and rebuild the frontend with a matching `VITE_API_BASE_URL` if you'd rather use a different port).

---

## Run locally

### Requirements

- Python 3.11+
- Node.js 18+
- [ffmpeg](https://ffmpeg.org/download.html) installed and on your PATH

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Backend runs at `http://localhost:8000`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Frontend runs at `http://localhost:5173`.

### One-shot start (Mac/Linux)

```bash
./start.sh
```

Starts both services in the background. Press `Ctrl+C` to stop both.

---

## TV mode

Turns a laptop plugged into a TV into the player, with phones as remotes.

1. Sign in on the laptop and press **TV mode** (top right), then **Start session**.
2. Everyone on the same Wi-Fi scans the QR code. They can sign in to queue songs from their own library, or join as a guest to control playback and the display.
3. Anyone connected can play/pause, skip, seek, set the volume, reorder or remove queued songs, and switch the TV between music video and visualizer, show/hide the fretboard and chords, and change the scale.

Reloading the TV page offers to resume the same session; **End session** (move the mouse to reveal it) disconnects everyone.

**Phones need to reach the laptop.** With Docker or a normal install this just works. Under WSL2 (the Windows launcher), run this once from an Administrator PowerShell, then `wsl --shutdown` and start the app again:

```powershell
powershell -ExecutionPolicy Bypass -File windows\enable-phone-access.ps1
```

It switches WSL to mirrored networking and opens port 8010 for Private networks. If the QR code ever shows the wrong address, use **Change** on the TV start screen to set it by hand. In dev, run Vite with `npm run dev -- --host` so phones can load the page.

---

## How the analysis works

- **Chords** come from [BTC](https://github.com/jayg996/BTC-ISMIR19) (MIT), a transformer trained for chord recognition. Its output is then aligned to the song's beat, so changes land where a player expects them. The 12 MB model downloads on first use into `backend/data/models`.
- **Stems** combine two [Demucs](https://github.com/adefossez/demucs) models: the fine-tuned `htdemucs_ft` for vocals, drums and bass, and `htdemucs_6s` to share out the rest between guitar, piano and other. They're saved as FLAC and add back up to the original song. Expect under a minute per song on a GPU, and much longer on a CPU.
- **Tab** uses [Basic Pitch](https://github.com/spotify/basic-pitch) (Apache-2.0) to hear the notes in the guitar stem. Techniques, fingering and bar lines (4/4 only) are worked out from there.

When either improves, older songs keep working and the app offers to redo them: **Improve chords** in the library, **Upgrade stem quality** in the stem mixer.

Backend tests: `cd backend && python -m unittest discover tests`

---

## Usage

1. Paste a YouTube URL into the input and click **Analyze** (playlist and share parameters are removed for you)
2. Wait for the download and analysis to finish (progress shown live)
3. The fretboard updates automatically as the song plays
4. Use the **Key** and **Scale** dropdowns to explore other scales manually
5. Toggle **Triads** to overlay chord tones on the fretboard
6. Click the **⚙** icon on the fretboard to customize highlight colors
