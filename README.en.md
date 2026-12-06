<div align="center">

# BoTube 6.3 · AI Media Player, Hi-Fi Audio Studio & YouTube Online

**Next-Gen Windows AI Media Player — Unifying Local Hi-Fi Library, YouTube Online 4K Studio, AES-Grade 64-bit Float WASAPI Exclusive Audio, Whisper CUDA ASR, Word-Level Karaoke, NVIDIA NVENC Export & DPAPI Encrypted Cookie Vault**

<p>
  <a href="https://diablo-loc.github.io/App-AI-media-player/"><img src="https://img.shields.io/badge/Official%20Website-BoTube%206.3-16332B?style=for-the-badge&logo=googlechrome&logoColor=77E0BE" alt="Official Website"/></a>
  <a href="https://github.com/Diablo-Loc/App-AI-media-player/releases/latest/download/BoTube_Setup.exe"><img src="https://img.shields.io/badge/Download%20Windows%20x64-BoTube__Setup.exe-77E0BE?style=for-the-badge&logo=windows&logoColor=0B1017" alt="Download Windows Installer"/></a>
</p>

<p>
  <a href="https://github.com/Diablo-Loc/App-AI-media-player/releases/latest"><img src="https://img.shields.io/github/v/release/Diablo-Loc/App-AI-media-player?style=flat-square&color=1F6FEB&label=Latest%20Release" alt="Latest Release"/></a>
  <img src="https://img.shields.io/badge/Version-6.3.0-2EA043?style=flat-square" alt="Version 6.3.0"/>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011%20x64-0078D6?style=flat-square&logo=windows&logoColor=white" alt="Platform Windows"/>
  <img src="https://img.shields.io/badge/GUI-PySide6%20%2F%20Qt6-41CD52?style=flat-square&logo=qt&logoColor=white" alt="PySide6 / Qt6"/>
  <img src="https://img.shields.io/badge/Audio-64--bit%20Float%20WASAPI-77E0BE?style=flat-square" alt="64-bit Float WASAPI"/>
  <img src="https://img.shields.io/badge/YouTube-4K%20GPU%20%2B%20DPAPI%20Vault-EF4444?style=flat-square&logo=youtube&logoColor=white" alt="YouTube 4K + DPAPI"/>
  <img src="https://img.shields.io/badge/AI%20%26%20Export-Whisper%20CUDA%20%2B%20NVENC-76B900?style=flat-square&logo=nvidia&logoColor=white" alt="Whisper CUDA + NVENC"/>
</p>

[Tiếng Việt](README.md) · **English** · [🌐 Official BoTube 6.3 Website](https://diablo-loc.github.io/App-AI-media-player/) · [📦 Download BoTube_Setup.exe](https://github.com/Diablo-Loc/App-AI-media-player/releases/latest/download/BoTube_Setup.exe)

</div>

---

**BoTube 6.3** is a next-generation Windows 10/11 64-bit desktop media player engineered for audiophiles, music lovers, and creators. Alongside its rock-solid local library, BoTube 6.3 delivers an **AES-grade 64-bit Float WASAPI Exclusive Audio Engine (`0` clips, `-165 dB THD+N`, `-192.7 dBFS` Null-Test)**, an isolated **YouTube Online 4K Hi-Fi Studio**, **Faster-Whisper CUDA transcription**, **Multi-LLM lyric translation (NLLB / Gemini / OpenAI / Claude)**, **syllable-accurate Word Karaoke with instant offline phonetics**, **NVIDIA NVENC hardware video export**, and a **SHA-256 verified GitHub Releases auto-updater** inside one ultra-responsive, privacy-first Dark Studio interface.

![BoTube 6.3 — For You Player with AMLL Word Karaoke, Offline Phonetics and 64-bit WASAPI Exclusive Audio](docs/images/botube-interface.png)

---

## Real Application Showcase

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/botube-youtube-home.png" alt="YouTube Online Hi-Fi Studio — 4K Discovery Grid"/>
      <p align="center"><b>YouTube Online Hi-Fi Studio</b> — Fluid 16:9 grid, auto-synced account feed via DPAPI Cookie Vault, Pill Mode &amp; live EQ</p>
    </td>
    <td width="50%">
      <img src="docs/images/botube-youtube-watch.png" alt="YouTube Online Watch Stage — Audio-Only Hi-Fi, BoTube AI Subtitles & Radio Mix Queue"/>
      <p align="center"><b>YouTube Watch &amp; Audio-Only Hi-Fi</b> — 64-bit OPUS stream, cached BoTube AI bilingual subtitles, Chapters &amp; Radio Mix</p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/images/botube-audio-lab.png" alt="Hi-Fi Audio Benchmark Lab — Live RTA Spectrum, EBU R128 & A/B Audition"/>
      <p align="center"><b>Audio Benchmark Lab</b> — Real-time RTA spectrum, Phase response, True-Peak, THD+N &amp; loudness-matched A/B audition</p>
    </td>
    <td width="50%">
      <img src="docs/images/botube-settings.png" alt="Studio Settings — Offline / Online Workspace Mode, Hi-Fi Audio & Live VI/EN UI"/>
      <p align="center"><b>Studio Settings &amp; Workspace Modes</b> — Switch between Both / Offline / Online-only modes &amp; instant VI ↔ EN UI</p>
    </td>
  </tr>
</table>

*All screenshots are captured directly from real PySide6 / Qt6 application views using neutral sample artwork and contain no personal media data.*

---

## Major Highlights in BoTube 6.3

| Pillar | What's New & Standout Capabilities |
| --- | --- |
| **Floating AI Capsule, ~2x Faster Cold Boot & End-to-End Hardening *(New in 6.3)*** | Redesigned **floating AI Progress Capsule** visible crisply above D3D11 video, Fullscreen, Mini-Player, and YouTube Online (click-through notices, auto-hide on Alt-Tab/modal dialogs); **nearly 2x faster cold boot (`~1.4s`)** via lazy `sounddevice`/WASAPI, YouTube `QMediaPlayer`, and Audio Lab init, removing 600+ excess `WheelGuard` container hooks, and **0 idle repeating timers**; **100% runtime EN/VI bilingual coverage**, Dark Studio `QMenu` contrast on Windows Light Mode, `temp_cache`-safe Explorer file handoff, and hardened YouTube/WASAPI recovery & thread shutdown lifecycles. |
| **AES-Grade Hi-Fi Audio Engine** | **AES Mid-Tread TPDF quantization**, zero-GC WASAPI **MMCSS `Pro Audio`** pump (`0 underflows`), unified mastering headroom across Offline & YouTube Hi-Fi, normalized **ITU-R BS.775-1 5.1/7.1 surround downmix (`rematrix_maxval=1.0`)**, **`NaN/±Inf` digital-blast protection** for corrupt files, and `+fastseek` local seeking. |
| **Audio-Only Hi-Fi Stage & Offline UX *(New in 6.2)*** | Dedicated **Audio-Only Hi-Fi Now Playing Stage** with ambient artwork backdrop & live telemetry badges; **3-mode repeat (`Off / All / One`)**, playback speed **`0.5x–2.0x`**, click-to-seek slider with hover time preview, drag-and-drop files/folders, Library sort/filter, **`K/J/L/M/0–9`** hotkeys, and **Single-Instance IPC** external file handoff. |
| **YouTube Smart Resume, Hotkeys HUD & Pagination *(New in 6.2)*** | Auto-saves YouTube watch progress with **red progress bars** on History cards, **`K/J/L/M/0–9/C/T/I`** hotkeys + floating stage HUD, infinite **Load More** pagination (Home / Search / Comments), Maximized restore after Fullscreen/Pill, and **1-click SHA-256 `yt-dlp.exe` updater**. |
| **Core Safety, Per-Device Mixer & Cache Manager *(New in 6.2)*** | **Atomic UTF-8 JSON persistence** guarding `setting.json`, **per-device Windows Volume Mixer memory** (speakers / headphones / USB DAC), proper Windows **AppUserModelID + PE metadata**, and a **Safe Storage Cache Manager** (cleans only orphan thumbs & temp files, never touches media/subtitles). |
| **YouTube Online 4K Hi-Fi & DPAPI Cookie Vault** | GPU-smooth 4K playback + **64-bit Float WASAPI Exclusive audio**, **1-click ⚡ Ultra-Lite Mode**, disk-cached **BoTube AI Subtitles (< 2 ms reload)**, **Windows DPAPI** encrypted Cookie Vault with zero-overwrite source shred & `SAPISIDHASH` (~0.25s) sync. |
| **Word Karaoke & NVIDIA NVENC Export** | Apple-Music-grade **AMLL Sing** syllable sweep, instant offline phonetics (`R`), **NVIDIA GPU `h264_nvenc` ⚡** subtitle + FX video burn-in, and **SHA-256 verified GitHub Releases** auto-updater. |

---

## Complete Feature Set

- **YouTube Online Hi-Fi Studio (100% Isolated from Offline Core):** personalized Home recommendations, Music hub, autocomplete Search, Playlists, Liked Videos, Watch Later, Watch History, Subscriptions, Comments, clickable Chapters, Audio-Only Hi-Fi stage, PiP Mini-Player, Dynamic Island Pill, and 1-Click Download handoff.
- **Offline Media Playback & Smart Library:** fast folder scanning (`.mp3`, `.mp4`, `.mkv`, `.flac`, `.wav`, `.mov`, `.avi`), instant metadata search, **For You** continuous queue, **Collections** (Favorites / Playlists / Most Played), **Smart Resume History**, fullscreen player, and **Mini Player**.
- **Hi-Fi Audio Studio:** remembered playback volume, non-destructive loudness balancing, dedicated DAC/headphone presets, 64-bit Parametric EQ, automatic WASAPI drop recovery, and real-time **Audio Lab** measurements.
- **Neural ASR & Fast Synced Lyrics:** prioritizes existing sidecar subtitles (`.lrc`/`.srt`/`.ass`) or verified **LRCLIB** vocal alignment (**< 1s**), falling back to **Faster-Whisper** (`tiny` → `large-v3`, CPU or NVIDIA CUDA) in **Lyrics** or **Dialogue / Film** mode.
- **Multi-LLM Translation & Genius Verification:** free offline translation via **NLLB-200** or poetic online translation via **Google Gemini**, **OpenAI (GPT-4o / GPT-5)**, and **Anthropic Claude** with cue-verified **Genius** lyric cross-checking.
- **Kinetic Subtitles, Karaoke & Editor:** display Original, English, Vietnamese, or bilingual tracks; **AMLL Sing**, shuriken, star, petal, and 60 FPS kinetic typography presets; **🎤 Karaoke Mode**; offline top-line phonetics (`R`); plus a full subtitle editor supporting `JSON`, `SRT`, `ASS`, and `LRC`.
- **Video + Lyrics Burn-In Export:** flexible canvas framing (`source`, `16:9`, `9:16`, `1:1`, `4:5`, `21:9`), resolutions up to 4K, custom FPS, safe-area anti-clipping, and automatic **NVENC** acceleration.
- **Source-Quality Media Downloads:** powered by `yt-dlp`, preserving native AAC/Opus audio streams or MP3 320 kbps with resumable partial downloads and 1-click auto-title detection.

---

## Installation & Upgrading (100% Safe 5.0 / 6.0 / 6.1 / 6.2 → 6.3 Upgrade)

### Fresh Install or Upgrade with `BoTube_Setup.exe`

**[🌐 Visit Official BoTube 6.3 Website](https://diablo-loc.github.io/App-AI-media-player/)** · **[⬇️ Download BoTube_Setup.exe](https://github.com/Diablo-Loc/App-AI-media-player/releases/latest/download/BoTube_Setup.exe)** · **[📋 All Releases](https://github.com/Diablo-Loc/App-AI-media-player/releases)**

1. Download **`BoTube_Setup.exe`** from [Releases](https://github.com/Diablo-Loc/App-AI-media-player/releases/latest) and run the Windows installer.
   - **Already running BoTube 5.0, 6.0, 6.1, or 6.2?** The 6.3 installer preserves the exact same `AppId`, upgrades cleanly in-place, and **preserves 100% of your library, playlists, subtitles (`storage/`), and offline AI models (`app_resources/`)**.
2. Launch BoTube from the Start Menu or Desktop shortcut. Hi-Fi playback, **YouTube Online Studio**, downloads, and existing subtitles work immediately.
3. **Before generating AI subtitles for the first time**, open **Settings → Download / Manage Offline AI Models**, choose a Whisper model (`large-v3` recommended for multilingual music on NVIDIA GPUs), and click **Start automatic installation**.
4. For completely offline translation (or local fallback when cloud APIs fail), also install **Offline NLLB-200**.
5. Pick your compute device (`CUDA` or `CPU`), **Workspace Mode** (`Both / Offline / Online`), content mode, and preferred translation provider in **Settings** (changes auto-save immediately).

![Install BoTube, download AI resources, select settings, and generate subtitles](docs/images/botube-setup-flow.en.svg)

### Automatic In-App Updates

BoTube ships with a native **GitHub Releases Auto-Updater**:
- Performs a lightweight background check once per day on startup (configurable or triggerable manually anytime in **Settings → Software Updates**).
- Downloads `BoTube_Setup.exe` strictly over HTTPS from GitHub, validates the Windows PE header (`MZ`), and verifies the **SHA-256 cryptographic digest** before launch.
- Hands off cleanly to Inno Setup (`/SILENT /CLOSEAPPLICATIONS`), closes BoTube safely, upgrades binaries in-place, and automatically relaunches BoTube as a normal non-elevated user.
- Never touches your `storage/` directory or `app_resources/` AI models.

### Disk Space Guidance

- `BoTube_Setup.exe` itself is lean and bundles only the app runtime, FFmpeg/FFprobe, and `yt-dlp`.
- Plan roughly **15–20 GB of free disk space** on the installation drive if you download a large Whisper model (`large-v3`), local `NLLB-200`, and PyTorch/CUDA libraries into `app_resources/`.
- Processed audio cache (`storage/audio-playback-cache/`) targets a ~**1 GiB** budget.

### Content Modes

| Mode | Best For | Processing Pipeline |
| --- | --- | --- |
| **Song Lyrics** · default | Music, MVs, lyric videos | Music-aware intro/credit guards, rhythmic cue grouping, word-level Karaoke timings, lyric translation prompts, and optional Genius verification. |
| **Dialogue / Film** | Movies, videos, podcasts | Natural pause/punctuation cue segmentation, bypasses music/Genius filters, and translates in natural dialogue style. |

---

## Keyboard Shortcuts

| Key | Action |
| --- | --- |
| `Space` | Play / Pause |
| `F` | Toggle Fullscreen |
| `Esc` | Exit Fullscreen |
| `←` / `→` | Seek Backward / Forward 10 seconds |
| `↑` / `↓` | Increase / Decrease Volume |
| `R` | Toggle top-line **Phonetics (Romaji / Pinyin / Korean)** during video playback |

---

## Running from Source & Building Releases

Target environment: **64-bit Windows 10/11, Python 3.11**. Place `ffmpeg.exe` and `ffprobe.exe` in `bin/` at the repository root (or `app_resources/bin/` / PATH).

### 1. Run from Source

```powershell
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe app/run_app.py
```

### 2. Build Portable Package & Windows Installer (One Command)

Requires `PyInstaller` (`pip install -r requirements-build.txt`) and **Inno Setup 6**:

```powershell
# Builds PyInstaller portable bundle -> compiles Inno Setup 6 -> outputs BoTube_Setup.exe + .sha256
.\packaging\build_release_installer.ps1 -BuildPortable
```

- Automatically reads the single-source version from `app/version.py` (`6.3.0`), invokes `build_app.py` without overwriting previous `dist/` outputs, compiles `packaging/BoTube_Setup.iss`, and writes `Installer\BoTube_Setup.exe` alongside `Installer\BoTube_Setup.exe.sha256`.
- For a dry-run source & tooling check without compiling: `.\venv\Scripts\python.exe build_app.py --dry-run`.

### 3. User Data Layout

```text
BoTube/
├── BoTube.exe                    # Main executable
├── _internal/                    # PyInstaller runtime (cleanly replaced on upgrade)
├── bin/                          # FFmpeg, FFprobe
├── icon/ & resources/            # Application icons
├── app_resources/                # Portable AI libraries, Whisper & NLLB models (100% preserved)
└── storage/                      # Library, playlists, subtitles, DPAPI Cookie Vault & cache (100% preserved)
```

---

## Development & Testing

Core source lives under `app/` (`core/`, `ui/`, `control/`, `ai/`, `pipeline/`, `translate/`, `subtitle/`, `download_core/`).

```powershell
$env:PYTHONPATH=".;app"; $env:KMP_DUPLICATE_LIB_OK="TRUE"; $env:QT_QPA_PLATFORM="offscreen"
.\venv\Scripts\python.exe -m unittest `
  tests.test_youtube_online `
  tests.test_hifi_audio_engine `
  tests.test_app_updater `
  tests.test_ui_settings_and_i18n `
  tests.test_app_optimization `
  tests.test_hardware_media_controls `
  tests.test_subtitle_studio `
  tests.test_nvenc_video_export `
  tests.test_word_karaoke_and_phonetics `
  tests.test_playlists_favorites_history `
  tests.test_download_studio -v
```

See [project documentation](docs/README.md), [feature parity contracts](docs/FEATURE_PARITY.md), [testing guide](tests/README.md), and [development rules](AGENTS.md).

## Current Limitations

- Neural ASR may occasionally mishear words or drift timestamps on rapid vocals, heavy backing mixes, or overlapping dialogue — review cues in the built-in Subtitle Editor before publishing.
- Online translation, YouTube streaming, and media downloads depend on network availability, API quotas, and upstream services; keep API keys and cookies strictly local.
- Audio presets enhance loudness consistency and eliminate digital clipping, but cannot restore details permanently lost to low-bitrate source compression.

## Licenses & Third-Party Resources

- Bundled Lucide icons are licensed under the [ISC License](app/ui/assets/icons/LICENSE).
- The optional offline [NLLB-200 distilled 600M](https://huggingface.co/facebook/nllb-200-distilled-600M) model is distributed under **CC-BY-NC-4.0** (non-profit research/personal license terms).
- Bundled third-party libraries, FFmpeg, `yt-dlp`, and AI models remain subject to their respective upstream licenses.
