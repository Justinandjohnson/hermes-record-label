# Local, provenance-first music understanding

## Goal

Keep unreleased audio on hardware controlled by the artist while ensuring every
timestamped observation is traceable to replayable source audio. Models may interpret
a clip, but they never invent its position on the song timeline.

## Pipeline contract

1. Decode locally to a canonical waveform without uploading it.
2. Record exact duration and detect active-audio/trailing-silence intervals.
3. Create overlapping clip windows. Each clip receives an immutable ID plus original
   `start_sec` and `end_sec`; timestamps come from the cutter, not the model.
4. Generate an optional time-aligned log-mel spectrogram for the same clip ID. It is
   supporting evidence, not a replacement for hearing the waveform.
5. Run a local audio-language model on each waveform clip, optionally with its
   spectrogram. Store observations against the clip ID only.
6. Give agents compact observations and a replay tool keyed by clip ID. Agents may
   interpret evidence but cannot emit a timestamp that was not assigned to that clip.
7. Preserve original clips, hashes, model/version, prompt version, and outputs so every
   claim is auditable and reproducible.

## Local model candidates

- **Qwen2-Audio-7B-Instruct:** first prototype candidate. Apache-2.0, explicitly
  supports music/song audio analysis, and has community quantizations that may fit a
  10 GB RTX 3080. Quality must be measured; quantized runtime support is not assumed.
- **Qwen2.5-Omni-7B:** stronger official audio results and Apache-2.0, but official
  BF16 inference requires roughly 31 GB GPU memory for short multimodal input. Use on
  a larger Tailscale-connected GPU host or test a supported quantization.
- **NVIDIA Music Flamingo:** highly relevant music-specialized capability, but its
  official checkpoint is non-commercial research only and targets A100/H100 systems.
  Do not make it the production label backend without a commercial license.

## Privacy boundary

Passing requires packet-level proof that raw audio, stems, waveforms, spectrograms,
embeddings, and prompts containing song content never leave the configured local or
artist-controlled Tailscale host. Disable cloud fallback: provider failure must stop
the pipeline visibly rather than upload the song elsewhere.

## Acceptance eval

- Real unreleased audio only; no mocked inference.
- Exact end-of-audio and trailing-silence detection.
- Clip IDs round-trip to byte-identical, replayable source windows.
- Timestamp attribution is derived solely from clip metadata.
- Blind comparison against the current Gemini baseline for musical specificity,
  grounding, structure, mix observations, actionability, latency, and VRAM.
- Network capture demonstrates zero audio egress during the local run.
- A model is promoted only if it meets the quality floor across several structurally
  different songs, not a single track.
