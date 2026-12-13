# Roost Demo Data and Speech Studio Implementation Plan

> 当前状态（2026-12-13）：语音实验室保留为正式功能；本计划中的演示数据、AI 素材和演示模式后来已按用户要求全部移除。当前行为以 `docs/superpowers/specs/2026-12-13-demo-speech-studio-design.md` 为准。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add clearly isolated demo content and a functional VoxCPM2 speech laboratory to the existing Roost Mac App.

**Architecture:** A standard-library Python generator creates an independent `data/demo` snapshot consumed by the existing SwiftUI loader. The speech page invokes the existing Python speech client as a helper, preserving Keychain handling and the verified display audio path while SwiftUI owns controls, playback and export.

**Tech Stack:** Python 3.9 standard library, SQLite, Swift 5, SwiftUI, AVFoundation, AppKit, existing Xcode project.

**Spec:** `docs/superpowers/specs/2026-12-13-demo-speech-studio-design.md`

## Global Constraints

- Never write or delete `data/roost.db` or formal recordings while generating demo data.
- Demo mode is off at launch and displays a persistent “演示数据” banner while active.
- Use official `ref_audio`, `ref_text`, `cfg_value`, `denoise`, `do_normalize` fields; reference WAV decoded size is at most 5 MiB.
- Do not add dependencies, commit files, restart Hub, or change firmware.
- Do not expose or persist the API key in new files or process arguments.

## Review Focus

- A mistyped demo output path must not replace formal data; test path rejection before generation.
- Reference text without reference audio must fail locally instead of calling the API.
- Incomplete/oversized/non-WAV reference input must fail with a useful error.
- Switching data modes must clear stale selections and resolve visit clip URLs against the active directory.
- Display playback must send the generated WAV rather than spending another API request.

---

### Task 1: VoxCPM2 request options and helper modes

**Files:**
- Modify: `hub/src/roost/speech.py`
- Create: `hub/tests/test_speech_studio.py`

**Interfaces:**
- Produces: `build_speech_payload(text, *, voice_description="", reference_audio=None, reference_text=None, cfg_value=None, denoise=False, do_normalize=True) -> dict`.
- Produces: `synthesize_studio(...) -> dict` writing the original WAV, and CLI `--studio`, `--send-wav`, `--display-ip` plus official option arguments.
- Preserves: existing `synthesize_alert()` default behavior and RTP conversion.

- [ ] Write unittest cases for default payload, description prefix, reference data URI, optional transcript, invalid/oversized WAV, transcript without audio, and blank text.
- [ ] Run `PYTHONPATH=hub/src python3 -m unittest hub/tests/test_speech_studio.py -v` and confirm failure because the new API is absent.
- [ ] Implement payload validation, original-WAV studio synthesis and existing-WAV display sending with the signatures above.
- [ ] Re-run the unittest command and the existing `.superpowers/sdd/2026-12-11-event-only-storage/speech_pcm_regression.py`; expect all checks to pass.

### Task 2: Isolated deterministic demo snapshot

**Files:**
- Create: `hub/src/roost/demo_data.py`
- Create: `hub/tests/test_demo_data.py`

**Interfaces:**
- Produces: `generate_demo_data(target: Path, evaluation_clips: Path, balcony_clip: Path) -> dict`.
- Produces: CLI `PYTHONPATH=hub/src python3 -m roost.demo_data` defaulting to `data/demo` and existing project assets.

- [ ] Write unittest cases proving five demo visits, two summaries, three species, copied playable MP4 files, repeatability, and rejection when the target is formal `data` or is not named `demo`.
- [ ] Run `PYTHONPATH=hub/src python3 -m unittest hub/tests/test_demo_data.py -v` and confirm failure because the generator is absent.
- [ ] Implement the generator using the existing `Storage` schema and explicit demo IDs/model/evidence text; copy assets without modifying sources.
- [ ] Re-run the test and generate the real `data/demo` snapshot; verify formal database counts and modification hash are unchanged.

### Task 3: SwiftUI demo switch and speech laboratory

**Files:**
- Modify: `macos/Roost/Roost/App.swift`, `DataStore.swift`, `RecordingsView.swift`, `VisitsView.swift`, `SummaryView.swift`
- Create: `macos/Roost/Roost/SpeechStudioView.swift`
- Modify: `macos/Roost/Roost.xcodeproj/project.pbxproj`

**Interfaces:**
- Consumes: `data/demo/roost.db`, `data/demo/live/*.mp4` and `python3 -m roost.speech --studio/--send-wav`.
- Produces: `RoostStore.toggleDemoMode()`, active-directory-aware refresh/clip resolution, and `RoostSection.speech`.

- [ ] Extend `RoostSelfCheck` with a demo snapshot assertion mode; run it before implementation and confirm it fails because the mode is unsupported.
- [ ] Implement active-directory selection, stale-selection clearing, demo toolbar/banner and visible demo labels in existing views.
- [ ] Implement speech controls, helper process execution, original-WAV playback/export and same-file display sending; register the new Swift file in Xcode.
- [ ] Build with the standard Release command and run self-checks against both `data` and `data/demo`; expect formal zero records and demo 5 visits/4 recordings/2 summaries.

### Task 4: End-to-end delivery verification

**Files:**
- Update: `docs/restart-checkpoint.md` with verified behavior and limitations.

- [ ] Use the Release App UI to switch demo mode, select visits, play/pause a clip, inspect distributions/summaries, then return to real data.
- [ ] Use the speech page to generate a real default/design utterance, play it on Mac, export it, and test a reference-WAV request using a valid consented project sample.
- [ ] Send one generated utterance to the small display and report ACK separately from subjective listening.
- [ ] Run all new Python tests, the existing speech RTP regression, Release build and both data self-checks; confirm Hub remains running and formal DB is unchanged.
