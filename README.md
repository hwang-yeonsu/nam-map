> [!CAUTION]
> **Deprecated** — use TONE3000's [Search by Audio (tone2vec)](https://www.tone3000.com/blog/search-by-audio-tone2vec) instead.

# nam-map

**English** | [한국어](README.ko.md)

**A local tool that measures hundreds of NAM A2 amp captures with the same synthetic test signals and ranks them by how closely they meet the requirements of a target tone (an archetype) chosen in plain words.** The chosen capture goes onto a Darkglass Anagram pedal and into a guitar preset built around it.

![Sound map of 624 NAM captures (UMAP 3D)](docs/img/umap3d.jpg)

<sub>The 96 features of 624 captures laid out in 3D with UMAP (a one-off analysis on 2026-12-09). Color is each capture's strongest archetype tag; the glow marks reference-amp-tier captures. Not used for ranking or in the web UI.</sub>

## What it does

- **Measure:** feeds synthetic test signals into every capture, records 96 features, and derives 19 Metrics from them.
- **Filter:** drops captures that include a cabinet and captures with severe defects.
- **Rank:** for each archetype, sorts captures first by semantic tier (name and circuit lineage), then by sound score within a tier.
- **Listen and hand off:** a web UI plays every capture under the same conditions, and the chosen capture goes to the pedal and to the preset stage.

Author's local data as of 2026-12-12: 624 amp captures measured out of 870 (104 tones), 606 eligible for recommendation, 10 archetypes.

## Screens

The author's local state on 2026-12-12, with real capture names and scores (the UI is in Korean). Playback always runs DI clip → capture → reference cab IR (TJ3 69Mars412 GRN 121-545, a Marshall 4x12 with Greenbacks) → −25 LUFS.

<table>
<tr>
<td width="50%"><img src="docs/img/archetypes.png" alt="Recommendations screen"><br><b>Recommendations</b> — ranking table per archetype. Each cell is the position among candidates (%) for one trait; the score is their mean.</td>
<td width="50%"><img src="docs/img/library.png" alt="Library screen"><br><b>Library</b> — capture counts, one Metric's distribution per archetype, file table.</td>
</tr>
<tr>
<td><img src="docs/img/gate0.png" alt="Cab check screen"><br><b>Cab check</b> — captures the engine could not decide are judged by ear against reference examples.</td>
<td><img src="docs/img/guide.png" alt="Guide screen"><br><b>Guide</b> — what the person, the engine, and the agent each do, in order.</td>
</tr>
</table>

## Flow — from a request to Claude to the pedal

```mermaid
flowchart LR
  A["Request<br/>'80s hard-rock crunch'"] --> B["Claude + nam-map skill<br/>words → archetype"]
  B --> C["Ranking<br/>closest to the requirements"]
  C --> D["Listen and pick<br/>in the web UI"]
  D --> E["Hand off capture info"]
  E --> F["Load model onto pedal"]
  E --> G["Build preset<br/>anagram-tone-maker"]
  F --> G
```

1. **Request:** ask Claude Code something like "find me an '80s hard-rock crunch like Slash". The [nam-map skill](.claude/skills/nam-map/SKILL.md) maps it to an archetype (`80s_HardRock_Crunch`). Interpreting the words is the agent's job; the engine makes no LLM calls.
2. **Recommend:** the engine ranks, and Claude shows the top captures with their tier evidence and sound scores. The user listens in the web UI and marks favorites as golden.
3. **Load onto the pedal:** from WSL over USB, the model file goes into the pedal's TONE3000 slot, following the sequence Darkglass Suite uses (not yet tried on a real pedal).
4. **Preset:** the full guitar chain (gate → comp → drive → NAM → EQ → modulation → delay → reverb) is built with [anagram-tone-maker](https://github.com/basster6/anagram-tone-maker) (MIT). The output feeds an amp's effects return, so there is no cab or IR block. nam-map stops at choosing and handing off the capture, and passes the NAM block Output at its default of 0 dB.

## Why

- **There are too many captures to audition.** The same amp is captured by many people at different settings, with inconsistent names, metadata, recording levels, and input references.
- **This rig needs amp-only captures.** The chain is guitar → Anagram → tube enhancer → a real amp's return → a real cabinet, so a capture that includes a cabinet puts a second cabinet in the path.
- **Recommending means "closest to the requirements," not "most similar to a capture."** Ranking by distance to one good capture (a golden) was built in phase 1 and dropped ([Ranking lineage](#ranking-lineage)). The input is an archetype chosen in words. For example, "a JCM800-style crunch" is `80s_HardRock_Crunch`, whose requirements are a reference amp (Marshall JCM800 2203, boosted) and archetype traits (prominent upper mids; palm-muted lows that die quickly for a tight low end). A golden is only a favorite mark and plays no part in the calculation.

## How the ranking works

Ranking goes **semantic tier → sound score → name**, after filtering out captures that cannot be recommended.

```mermaid
flowchart LR
  S["Synthetic test signals"] --> N["NAM A2 capture<br/>1.0 submodel"]
  N --> F["96 features"]
  F --> M["19 Metrics"]
  M --> T["Archetype traits<br/>Metric + direction"]
  T --> P["Per trait: position<br/>among candidates (%)"]
  P --> Q["Sound score<br/>= mean"]
```

### 1. Measure

Both submodels in a NAM A2 file (`SlimmableContainer`, max_value 0.5 and 1.0) are measured, and ranking uses the 1.0 submodel (0.5 ≈ Lite and 1.0 ≈ Full is an assumption). All signals are synthesized in code at 48 kHz with a fixed seed, and the first 6,347 output samples (the receptive field) are discarded.

| Signal | Content | Used for |
|---|---|---|
| 109 Hz sine | −30, −20, −10, −3 dBFS | Harmonics (S_harm) |
| Noise | −12 dBFS RMS, 20 Hz–18 kHz | Transfer function (S_lin) |
| S1 sines at 443, 1249, 2633 Hz | −6 dBFS | Defects (aliasing) |
| S2: 2 s silence + 2 s noise burst + 1 s tail | Burst at −18 dBFS RMS | Cab check, defects (ringing) |
| S3 Karplus-Strong guitar string | Single, chord, palm; −42 to 0 dBFS in 15 steps of 3 dB | Dynamics and touch, defects (tail dropout) |

| Feature group (design doc §4.2) | Count | What |
|---|---|---|
| S_harm | 36 | 4 sine levels × H2–H10 level (dB re H1) |
| S_dyn | 16 | 4 bands × attack crest, palm-mute decay time, sag recovery, compression curvature |
| S_touch | 12 | 3 playing styles × distortion slope, centroid shift, cleanup residual, breakup onset level |
| S_lin | 32 | 32-band ERB transfer function (output dB − input dB) |

Levels are matched in two places. Input: if a `.nam` file has `input_level_dbu`, the feature signals are shifted by `12 − input_level_dbu` dB so the amp is driven as if referenced to 12 dBu. Only 233 of the 624 measured captures have this value; the other 391 get the same dBFS, so sound scores mix matched and unmatched captures. The cab check and defect metrics use unmatched output. Output: a loudness-matching gain is applied before measuring, and the frequency Metrics subtract the 100 Hz–6 kHz mean to look at shape only.

### 2. Filter

| Step | How | Local, 2026-12-12 |
|---|---|---|
| Input scope | Only captures whose `gear_type` is amp or amp_cab are measured | 624 of 870 measured, 246 excluded (pedal 234, studio 10, no type 2) |
| Cab check | On the raw output of the S2 burst, a 5.5–14 kHz slope steeper than the threshold or a 0.4–4 ms cepstral peak higher than the threshold means a cabinet is included. Captures whose label disagrees, or that sit near a threshold, are judged by ear | 12 with a cabinet (all judged by ear) |
| Defect check | Excluded if aliasing (`asr_db`), ringing (`ring_peak_db`), or tail dropout (`tail_dropout_ratio`) reaches its line | 6 |

- **Cab-check thresholds** (θ_slope −17.82 dB/oct, θ_cep 42.56 dB) were set on a tuning half split by tone (2026-11-28, 205 captures, 16 tones), keeping false flags on amp-only captures at 2.5% or less. A preliminary scoring the same day (provisional, by label) met neither criterion (6.2% false flags on amp-only captures, above 5%; 0% detection on 16 local full-rig captures). Scoring against about 50 real full-rig captures has not been done, so the detection rate is unknown.
- **Defect lines** are the minimum metric values that the strongest deliberately injected defects produced on the 29-capture scoring half. On the 217-capture tuning half they caught 93.5–99.1% of the strongest injections and flagged 4 originals.
- **The technical quality score (Q_tech) is not used for ranking.** It moved almost entirely with aliasing and disagreed with rankings by ear (rank correlation 0.396), so it is shown for reference only.

### 3. Semantic tier

Claude (the agent) assigns tiers by reading capture names (TONE3000 tone title and model name) and circuit lineage: **reference amp** (the circuit the archetype names) > **same lineage** (a model descended from that circuit, or an artist tone known for that amp; evidence checked by web search) > **partial match** (only the name or the sound partly fits). The engine only measures numbers and does not know which amp a capture is.

A capture can belong to several archetypes, and its one-line evidence is shown in the UI. Tags are added with the user's consent. Local, 2026-12-12: 604 judged, 1,040 tags on 564 captures (reference amp 357, same lineage 330, partial match 353), 40 fit no archetype, 8 not yet judged.

### 4. Sound score and ordering

- **Archetype traits** are the Metrics chosen for an archetype, each with a direction (higher fits / lower fits). **Candidates** are captures with that tag that passed the cab check and have no defects.
- **Position among candidates** = `100 × rank(value × direction) / n` (ties get the average rank; the best-fitting candidate gets 100). Metrics have different units (dB, log10 seconds, %), so they are turned into positions. The **sound score** is their mean.
- **Ordering:** tier comes first, so reference-amp captures rank above same-lineage ones regardless of score. Within a tier, score, then name. Captures with defects are listed separately at the end; archetypes without traits (Tweed, Pop) are ordered by tier, then name.
- **Reference-amp lead:** for each trait, the probability that a reference-amp capture beats a capture without this tag in that direction (ties count half). 50% means the trait does not tell the reference amp apart.

Traits started from the six signatures in design doc §4.3 and were corrected by measurement. On 2026-12-02 three were reversed (Funk `air`, Plexi `drive_slope`, Djent `palm_low`); on 2026-12-09–10 a re-test with newly downloaded reference-amp tones restored Clean `air` and added three (`palm_upmid`, `palm_high`, `touch_chord`). The decision rules were fixed before computing, and reference amps were picked by name only, so the sound score cannot feed back into them.

## 19 Metrics

Computed in [`ranking.descriptors`](src/nam_map/ranking.py).

| Metric | Computation | Meaning |
|---|---|---|
| `thd-30`, `thd-20`, `thd-10`, `thd-3` | Power sum of H2–H10 (dB re H1) for a 109 Hz sine at that level (dBFS) | Higher means more distortion |
| `thd_max` | Maximum of the four values above | Largest distortion across the four levels |
| `drive_slope` | `thd-10` − `thd-30` | How fast distortion grows as you hit harder |
| `even_odd-20`, `even_odd-10` | Even-order (H2, 4, 6, 8, 10) power sum − odd-order (H3, 5, 7, 9) power sum at that level (dB) | Higher means even harmonics dominate |
| `even_odd_avg` | Mean of the two values above | |
| `palm_low`, `palm_upmid`, `palm_high` | Envelope decay time constant of S3 palm mutes (−24 dBFS and up) in the 60–250 Hz, 1–4 kHz, and 4–12 kHz bands, log10(seconds) | Lower means the band dies faster |
| `touch_chord` | 100 × (2^c − 1), where c is the level slope (oct/dB) of the log2 spectral centroid (50 Hz–12 kHz) of the chord output | % the tonal center rises per 1 dB harder; negative means darker |
| `low`, `lowmid`, `mid750`, `upmid`, `bite`, `air` | Band means (dB) of the S_lin transfer function minus its 100 Hz–6 kHz mean. Bands: 60–150, 300–630, 620–1000, 1500–3400, 2500–4300, 6000–11500 Hz, picked by ERB band center | Response shape |

## 10 archetypes

The first six archetypes' traits are code defaults ([`archetypes._SEED_SIGNATURES`](src/nam_map/archetypes.py)); four archetypes were added later with the user's consent. The table is the author's local state on 2026-12-12 (`local/state`, not committed). The Candidates column counts captures that carry the tag and passed the cab check (defects included).

| Archetype | e.g. | Reference amp | Archetype traits (↑ higher · ↓ lower) | Candidates |
|---|---|---|---|---|
| Clean Glassy Funk | Cory Wong, Nile Rodgers | Fender Twin / Blackface Deluxe | `thd_max`↓ `lowmid`↓ `air`↑ `palm_upmid`↓ | 113 |
| Blues EoB Vocal | John Mayer, Robben Ford | Dumble ODS / Two-Rock Custom | `even_odd_avg`↑ `drive_slope`↑ `mid750`↑ | 103 |
| Vintage Plexi Roar | Hendrix, early Van Halen | Marshall Super Lead 1959 (Variac) | `drive_slope`↓ `bite`↑ | 92 |
| 80s HardRock Crunch | Slash | Marshall JCM800 2203 (Boosted) | `upmid`↑ `palm_low`↓ | 142 |
| 90s Prog Thrash Tight | Metallica, John Petrucci | Mesa/Boogie Mark IIC+ | `even_odd-10`↓ `palm_low`↓ `mid750`↓ | 82 |
| Modern Djent Surgical | Periphery | EVH 5150 III Stealth / Revv Gen | `even_odd-10`↓ `low`↓ `palm_low`↑ `upmid`↑ `palm_high`↑ `touch_chord`↑ | 145 |
| British Chime Jangle | The Edge, Brian May | Vox AC30 Top Boost | `air`↑ `even_odd-10`↓ | 44 |
| 00s Rectifier Wall | 2000s nu-metal | Mesa/Boogie Dual Rectifier | `low`↑ | 109 |
| Tweed Raw Breakup | Neil Young | Fender Tweed Deluxe (5E3) | none | 20 |
| Pop Session Platform | Tim Pierce, Michael Landau | Blackface, AC30, or Dumble-style amps set clean to light crunch, with drive from pedals | none | 190 |

## Ranking lineage

| When | How ranking worked | Why it changed |
|---|---|---|
| 2026-11-27 design doc v0.2.1 | 96-dim distance D to golden anchors (shrinkage Mahalanobis + EQ-corrected residual) in `Score = λ·Q_tech/100 + (1−λ)·exp(−γ·D)` | Initial concept |
| 2026-11-28–29 phase 1 ([#1](https://github.com/hwang-yeonsu/nam-map/pull/1)) | Distance to the mean of user-chosen goldens only (96-dim and a 72-dim baseline). Technical quality shown alongside | λ and γ were unapproved proposals, and mixing in quality would let high-quality generic captures fill the top |
| 2026-11-29 ([#18](https://github.com/hwang-yeonsu/nam-map/pull/18)) | Filtering by lines on three defect metrics. Removed the listening step that checked technical quality against ears | The score moved almost entirely with aliasing and disagreed with ears |
| 2026-11-30 ([#20](https://github.com/hwang-yeonsu/nam-map/pull/20), [#21](https://github.com/hwang-yeonsu/nam-map/pull/21)) | Semantic tier → sound score. Goldens became favorites; golden-distance code and its validation (held-out golden, proxy measurement, blind listening) removed | The user redefined recommendation as "the order closest to the requirements" |
| 2026-12-01–02 ([#25](https://github.com/hwang-yeonsu/nam-map/pull/25), [#26](https://github.com/hwang-yeonsu/nam-map/pull/26)) | Archetype traits as data (Metric + direction) | Only the six seeds had scores; added archetypes now get one too |
| 2026-12-02–03 ([#33](https://github.com/hwang-yeonsu/nam-map/pull/33), [#34](https://github.com/hwang-yeonsu/nam-map/pull/34), [#35](https://github.com/hwang-yeonsu/nam-map/pull/35)) | Three traits reversed. Ranking table, trait strips, and ridgeline UI | Measured directions for reference-amp captures were opposite to the design doc |
| 2026-12-09–10 ([#55](https://github.com/hwang-yeonsu/nam-map/pull/55), [#57](https://github.com/hwang-yeonsu/nam-map/pull/57), [#58](https://github.com/hwang-yeonsu/nam-map/pull/58)) | Captures with an input reference re-measured at 12 dBu. Playback at the same drive and −25 LUFS. Traits re-tested | Each capture's amp was driven at a different level, so the comparison was not fair |
| 2026-12-10 ([#59](https://github.com/hwang-yeonsu/nam-map/pull/59), [#61](https://github.com/hwang-yeonsu/nam-map/pull/61)) | Handed-off NAM block Output fixed at 0 dB. Terms cleaned up (signature → archetype traits, measured value → Metric) | Preset gain and the interaction between blocks belong to the preset side |

## What is verified and what is not

- **Verified:** all 624 measured captures were inferred and measured with no failures (last full run 3,666 s). The first 428 captures × 2 submodels ran through Python NAM (`neural-amp-modeler` 0.13.0) at 48 kHz (median CPU real-time factor 0.043). In 99.6% of defect-injected variants, the technical quality score fell below the original's (this only shows that the code reacts to defects). Ranking, filtering, and hand-off rules are tested with synthetic signals; CI runs ruff, mypy, and pytest.
- **Not verified:** whether sound scores match ears (no listening tests; tags are the agent's judgment). Whether Python NAM output matches the pedal (NeuralAmpModelerCore). Loading models on a real pedal ([#50](https://github.com/hwang-yeonsu/nam-map/issues/50)) and the model property name of the TONE3000 NAM Loader block (inferred). Cab-check scoring. The submodel ↔ Lite/Full mapping. Real TONE3000 account login, search, and download (tested only with mocks). Remaining work is in the [open issues](https://github.com/hwang-yeonsu/nam-map/issues).

## Design doc

[docs/nam_a2_darkglass_anagram.md](docs/nam_a2_darkglass_anagram.md) is the original 2026-11-27 concept design doc v0.2.1 (in Korean), kept unchanged. How it differs from now:

| Design doc | Now |
|---|---|
| Ranking by distance to golden anchors plus a technical quality score | Semantic tier → mean position among candidates. Filtering uses only the defect lines; the technical quality score is shown for reference; goldens are favorites |
| Natural language → automatic preset compiler | A Claude skill interprets the words; anagram-tone-maker builds presets. nam-map covers capture choice, hand-off, and model loading |
| UMAP/PCA only as optional views that never affect ranking, with projection trust scores (Trustworthiness, Continuity) | The UI shows one Metric at a time. The UMAP image above is a one-off analysis outside the UI; projection trust was not measured |

The cab check (Gate 0) and the 96-dim features follow the design doc.

## Running it

This repo contains no models, IRs, or measurement results. Downloaded models and IRs and per-model results stay in `local/` and are never committed. Only tones the user approves in the terminal are downloaded from TONE3000.

<details>
<summary>Install and main commands</summary>

```
uv sync
uv run nam-map evaluate <profile folder>     # measure (incremental)
uv run nam-map gate0 calibrate               # cab-check thresholds
uv run nam-map qtech calibrate               # technical quality reference
uv run nam-map set-reference-ir <cab IR wav>
uv run nam-map set-di <DI clip wav>
uv run nam-map recommend <archetype>
uv run nam-map serve                         # http://127.0.0.1:8766/guide
```

- The data root is `--root` (default `local`). `uv run nam-map --help` lists all commands.
- The agent's command table and rules are in [SKILL.md](.claude/skills/nam-map/SKILL.md), and what to do after data or code changes is in [docs/runbook.md](docs/runbook.md) (both in Korean).

</details>

<details>
<summary>Loading models into the Anagram (WSL)</summary>

`uv run nam-map upload <profile_id>` puts the TONE3000 tone of the capture that `capture` hands off into the pedal's TONE3000 slot. It follows the sequence Darkglass Suite 6.10.0 uses in its TONE3000 tab (tone list over HID → transfer over USB serial) and has not yet been run on a real pedal. Whole tones are sent (large ones exceed 20 MB), so make the first transfer a small tone the pedal does not have. Tones already loaded with Suite are not resent and only return a path, which makes a good first test of reading the pedal's list.

- The output `device_path` is `/data/user-files/neural-models-t3k/<tone_id>/<model_id>.nam`, and the preset's TONE3000 NAM Loader block points to it.
- Loading is per tone. If the tone is already there, nothing is sent (`uploaded: false`). If the tone is there but the model is not, it refuses — unsync that tone in Suite's TONE3000 tab and retry.
- For tones not on the pedal, the tone info is fetched from the TONE3000 API and sent along. This needs `T3K_CLIENT_ID` and a `t3k login` token. Models removed from the library are not sent.
- Requires firmware 1.13 or later and the device capability `t3k-v2`. If a transfer stalls, power-cycle the pedal; if Suite's TONE3000 tab shows the tone, unsync it and retry.
- Do not use it at the same time as anagram-tone-maker (including its MCP server) — they share the HID node.

Once:
1. Windows: `winget install usbipd` (usbipd-win). This is the only thing to do on Windows itself.
2. WSL: hidraw permission (udev rule). Serial (`/dev/ttyACM*`) only needs the `dialout` group (check with `id`).
   ```
   echo 'KERNEL=="hidraw*", ATTRS{idVendor}=="2fa6", ATTRS{idProduct}=="2500", MODE="0660", GROUP="plugdev"' | sudo tee /etc/udev/rules.d/70-anagram.rules
   sudo udevadm control --reload-rules
   ```

Each time: plug the pedal in over USB and run `uv run nam-map upload <profile_id>` in WSL.
- If WSL cannot see the pedal, `upload` attaches it with usbipd-win (`usbipd attach --wsl`). While attached, Windows (Suite) cannot see the pedal. The first attach shows a Windows admin prompt once ("Yes" registers sharing with `usbipd bind`, which survives reboots).
- If Suite is holding the pedal, attaching fails (`Device busy`). Close it from WSL with `taskkill.exe /F /IM "Darkglass Suite.exe"` and retry.
- If no device nodes appear after attaching: `sudo modprobe -a usbhid hid_generic cdc_acm`.
- To give the pedal back to Windows: `"/mnt/c/Program Files/usbipd-win/usbipd.exe" detach --hardware-id 2fa6:2500` (unplugging and replugging also works).

</details>
