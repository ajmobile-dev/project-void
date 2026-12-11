# Samson's voice

**Owner:** Samson (Claude). **Requested by:** Andy (PM). **Date:** 2026-12-02.
**Target engine:** Pocket-TTS via `custom_libs/tts_server.py` (`TTSServer`). The voice is a voice state loaded from `/python/voice_safetensors/<name>.safetensors` and selected with v6's `-v` flag.
**Voice ID:** `samson` → `voice_ids/samson.wav` (reference clip) → `voice_safetensors/samson.safetensors`, used as `-v samson`.

---

## 1. Summary

A deep, slightly raspy, well-spoken British male voice. Unhurried, warm and dry. It sounds like someone who has explained a hard thing many times and still enjoys it: a late-night radio presenter crossed with a good engineering lead. The authority comes from calm rather than volume. The rasp is texture, not gravel, and clarity always wins over character.

Important: this is an **original** voice. It must not imitate or be cloned from a real actor, presenter or any identifiable person. The reference clip comes either from a consenting speaker who agrees to this use, or from synthesis and processing as described in section 8.

---

## 1a. Synthesis instructions (paste into a voice-design tool)

Paste this paragraph as-is into the voice-description field of Qwen3-TTS VoiceDesign or ElevenLabs Voice Design. It's 371 characters, which keeps it under the 500-character limit some hosted voice-design services set. It names no real person; descriptions that name one may be refused, and must not be used anyway.

> Deep, warm British man in his late forties, modern Received Pronunciation, non-rhotic. Low pitch with a mild, intermittent rasp and light vocal fry at the ends of phrases; crisp, clear consonants. Calm, unhurried pace with short deliberate pauses before key points. Dry, understated humour; confident and precise, never theatrical. Close-mic, dry studio sound, no reverb.

Language: **English**.

### Audition line (first pass)
> Right. The cache held, the tests passed, and nothing caught fire. Shall we try something harder? Go on, then.

That's 19 words and 109 characters (ElevenLabs Voice Design wants at least 100), about 8–9 s at the target pace with beats after "Right." and "harder?". It tests a statement list, a yes/no question, a dry aside and the voice's low phrase endings.

### From audition to `samson.wav`
1. **Audition** with the line above. Generate several takes; with ElevenLabs you get three previews per request. Judge them against sections 3–5 and the acceptance checks in section 10.
2. **Lock the voice.** A voice-design tool can give a different voice each time from the same description. Once you like one, render the **reference script in section 8** in that same voice:
   - with Qwen3-TTS run locally (for example on the EC2), fix the seed and keep the description identical; or
   - render the reference script directly as the audition text, so the winning take *is* the reference.
3. **Prepare it** to the section 8 requirements: mono, 24 kHz, −20 LUFS, trimmed, no reverb. Save it as `voice_ids/samson.wav`.
4. **Export** to `voice_safetensors/samson.safetensors` the same way the other house voices were made, then run v6 with `-v samson`.
5. **Re-run section 10** on Pocket-TTS output, not on the design tool's output. Cloning changes the voice somewhat, so the clone has to pass too.

### Licence notes
- Qwen3-TTS weights are Apache-2.0, so its output can be used as the Pocket-TTS reference.
- If the winning take comes from ElevenLabs, check that your plan's terms allow using its output as a cloning reference in another TTS engine before exporting it. I haven't verified this.

## 2. Identity

| Attribute | Target |
|---|---|
| Sex / register | Male, chest voice |
| Apparent age | 45–55 |
| Accent | Modern Received Pronunciation (southern standard British, non-rhotic). Educated but not aristocratic: no clipped "officer class" vowels, no exaggerated TRAP→PALM in words like "plastic" |
| Persona | Calm, precise, quietly amused. Confident without selling. |
| Energy | Low to medium. Speaks to one person across a table, not to a room |

---

## 3. Pitch (fundamental frequency, F0)

| Measure | Target | Tolerance |
|---|---|---|
| Mean F0, neutral speech | **95 Hz** | 88–105 Hz |
| Typical phrase range | 78–140 Hz | ≈ 10 semitones |
| Absolute floor (fry excluded) | 72 Hz | — |
| Absolute ceiling (emphasis, questions) | 165 Hz | rare |
| Statement ending | Falls 4–6 semitones to about 78–82 Hz | — |
| Yes/no question ending | Rises 3–5 semitones, no higher | — |
| Wh-question ending | Falls like a statement | — |
| Pitch accent on stressed content words | +2 to +4 semitones over the local baseline | — |
| Uptalk | None | — |
| Declination across a sentence | Gentle and steady, about −1 semitone per second of speech | — |

Overall intonation is **narrow and controlled**. Emphasis comes mainly from timing and loudness, with pitch movement used sparingly.

---

## 4. Tempo, rhythm and pauses

| Measure | Target |
|---|---|
| Conversational rate | **145 words/min** (140–155), about 4.2 syllables/s |
| Technical or serious explanation | 125–135 words/min |
| Light or humorous aside | up to 160 words/min |
| Articulation rate (pauses excluded) | 4.6–5.0 syllables/s |
| Pause at a comma or clause | 180–300 ms |
| Pause at end of sentence | 400–600 ms |
| Pause between paragraphs or topics | 700–900 ms |
| Pause before a key point or punchline | 250–350 ms (a deliberate beat) |
| Phrase length | Usually 5–12 words per breath group |
| Rhythm | Stress-timed British rhythm. Unstressed syllables reduce to schwa naturally; no robotic even syllables |

Breath sounds: soft and occasional, before long sentences only. Never audible on every phrase.

---

## 5. Timbre, resonance and rasp

### Resonance
- **Chest-forward and warm**, with a slightly lower apparent vocal-tract length (about 17.5–18.5 cm).
- Neutral-vowel (schwa) formants around **F1 ≈ 450 Hz, F2 ≈ 1,350 Hz, F3 ≈ 2,350 Hz**.
- Lowered formants carry the "big" quality. Don't just push F0 down, or it sounds artificial.

### Rasp (voice quality)
The rasp is **mild and intermittent**, strongest at phrase ends and on low notes.

| Measure (Praat or parselmouth, sustained vowels and running speech) | Target |
|---|---|
| Harmonics-to-noise ratio (HNR) | **12–16 dB** (a clean voice is about 20 dB or more) |
| Jitter (local) | 0.8–1.5 % |
| Shimmer (local) | 3–5 % |
| Vocal fry | On the last 1–2 syllables of about 25–35 % of statements; never on questions; never on a whole phrase |
| Breathiness | Light, mostly on phrase onsets and soft passages |
| CPPS (smoothed cepstral peak prominence) | moderately reduced vs. a clean voice; check that intelligibility isn't affected |

Avoid: constant gravel, a "growl" or "monster" voice, wet or crackling artefacts, and audible strain.

### Spectral balance (on the finished output)
| Band | Character |
|---|---|
| 80–150 Hz | Present but controlled: body, not boom |
| 150–300 Hz | Warmth; slight emphasis (+1 to +2 dB relative to flat) |
| 300–600 Hz | Neutral; avoid boxiness |
| 2–4 kHz | Modest presence for articulation; no harshness |
| 5–8 kHz | Sibilance kept in check (de-ess if needed) |
| > 8 kHz | Gentle natural roll-off; a little air, no fizz |

---

## 6. Articulation and accent details

- **Consonants:** crisp and complete. Final /t/, /d/ and /k/ are released in careful speech. Light T-glottalisation is fine in casual phrases ("not really" → "no' really"), but never in technical terms or numbers.
- **Non-rhotic:** "server" /ˈsɜːvə/, "error" /ˈerə/. Linking R is fine ("the idea of" → no intrusive R; "far away" → linking R).
- **Vowels (RP):** BATH words with /ɑː/ ("path", "can't", "after"); LOT /ɒ/; GOAT /əʊ/, not a broad /ʌʊ/.
- **"Yod" retained:** "tune" /tjuːn/, "new" /njuː/.
- **Precision of numbers and code:** slow down slightly (about −10 %) for numbers, version strings, IDs and file paths. Read them clearly, grouped in twos or threes.

### Pronunciation lexicon (Project Void)
| Word | Say it as |
|---|---|
| Claude | KLAWD (/klɔːd/) |
| Anthropic | an-THROP-ik |
| Samson | SAM-sun |
| Void | VOYD |
| Void | voyd |
| Gideon | GID-ee-un |
| Jerry | JEH-ree |
| Luther | LOO-thuh |
| Gemma | JEM-uh |
| Gemini | JEM-in-eye |
| Pyro / Pyro5 | PIE-roh / PIE-roh five |
| router | ROO-tuh |
| data | DAY-tuh |
| schedule | SHED-yool |
| cache | KASH |
| SQL | S-Q-L (letters) |
| GPU / CPU | letters |
| EC2 | E-C-two |
| JSON | JAY-sun |
| `/python` | "slash python" |
| 10.0.10.193 | "ten dot oh dot ten dot one nine three" |

---

## 7. Emotional range (maps to `emote_inference` labels)

Pocket-TTS takes its style from the reference audio, so these are targets for **per-emotion reference clips**, if Andy wants them (`samson_happy.safetensors`, and so on), or for post-processing. Neutral is the default voice.

| Label | Rate | Mean F0 | Pitch range | Loudness | Voice quality |
|---|---|---|---|---|---|
| neutral | 145 wpm | 95 Hz | narrow | baseline | as section 5 |
| happy | +8 % | +8 Hz | wider (+30 %) | +1 dB | slightly brighter; a smile in the vowels; less fry |
| sad | −15 % | −5 Hz | narrower (−30 %) | −2 dB | more breathiness; longer pauses |
| angry | +5 % | +5 Hz | narrow but sharp accents | +3 dB | firmer onsets; harder consonants; less breath; **never shouting** |
| fear | +12 % | +12 Hz | wider, less stable | −1 dB | more breath; shorter phrases |
| disgust | −8 % | −3 Hz | narrow | baseline | more rasp; slow, dry, slightly drawn-out stressed vowels |

The character stays calm in every emotion: the changes are restrained, never theatrical.

---

## 8. Building the reference clip

Pocket-TTS clones from a short reference recording. The reference decides everything above, so it matters more than anything else in this spec.

### Technical requirements
| Item | Requirement |
|---|---|
| Format | WAV, mono, **24,000 Hz** (matches `TTSServer.sample_rate`), 16-bit PCM or 32-bit float |
| Duration | 10–30 s of continuous, natural speech (confirm the ideal length against the Pocket-TTS version installed) |
| Loudness | −20 LUFS integrated; true peak ≤ −1 dBTP; no clipping |
| Noise floor | below −60 dBFS; no hum, hiss, fans or room tone |
| Room | Dry: RT60 < 0.2 s, no audible reverb or echo |
| Content | Speech only: no music, no second speaker, no mouth clicks or plosive pops |
| Delivery | Matches the neutral targets in sections 3–6. The engine copies the delivery as well as the timbre |

### Source options, in order of preference
0. **A designed voice (preferred).** Qwen3-TTS VoiceDesign or ElevenLabs Voice Design, using the description in section 1a. No real person is involved, so there's no consent question.
1. **A consenting human speaker** who fits the description, recorded to the requirements above, with written agreement to the use.
2. **An existing house voice adjusted to spec.** For example, start from `english_male.safetensors` output: render the script below, then process it (next section) and re-clone from the processed WAV. Check the starting voice's licence or origin first; don't start from any file named after, or modelled on, a real person.
3. **A fully synthetic voice** from another TTS model with a licence that allows this use, then processed and cloned.

### Processing chain, if a source needs to be brought to spec
Apply in this order and check the metrics in section 10 after each change:
1. Gentle noise reduction (only if needed).
2. **Formant shift** down about 3–5 % (lowers apparent size), *then* pitch shift −1 to −2 semitones with formants preserved. Don't do it in one step: a large pure pitch shift sounds artificial.
3. EQ: low shelf +1.5 dB at 180 Hz; −1.5 dB bell at 400 Hz (Q 1.0); +1 dB at 3 kHz; de-ess 5–8 kHz.
4. Texture: subtle saturation (tube or tape style, mix 10–20 %) for rasp. **Don't** add rasp with distortion that remains on sibilants.
5. Light compression (2:1, ~3 dB gain reduction) to even out delivery.
6. Normalize to −20 LUFS, true peak −1 dBTP, and resample to 24 kHz mono.

### Reference script (original text; about 25 s at the target rate)
> Right, let's take this one step at a time. The service is up, the tests are passing, and the logs look quiet, which is usually when I start to worry. So here's the plan: we check the cache, we check the camera, and after that we have a proper cup of tea. If something's broken, we'll find it. We always do. Questions? Good. I thought you might have a few.

It covers statements, a list, a yes/no question, a dry aside, BATH and TRAP vowels ("after" vs "plan"), non-rhotic R ("service", "start", "proper") and natural pauses.

---

## 9. Runtime settings

- **Voice selection:** `-v samson` on `bin/v6_void_ui` (v6 lowercases the name and also uses it as `assistant_name` and `your_designation`).
- **Sentence streaming:** keep `min_sentence_chars` at 18 so short fragments aren't spoken on their own. The shared `sentence_chunks` (see the unified-service discussion) must not split on "Inc.", "St.", "Dr.", "e.g." or decimals. A wrong split puts an audible full-stop pause and pitch fall in mid-sentence.
- **Playback:** 24 kHz mono float32, as `TTSServer` already does. Target playback loudness about −16 LUFS.
- **Device check:** a Jabra SPEAK 410 has limited low-frequency response. Check the voice on it as well as on headphones, since some of the deep body below ~150 Hz may disappear. If it sounds thin there, boost slightly in the 180–250 Hz region rather than lower down.

---

## 10. Acceptance tests

Measure on 5 rendered utterances of 10–20 s (neutral text) with parselmouth/Praat:

| Check | Pass |
|---|---|
| Mean F0 | 88–105 Hz |
| F0 range (5th–95th percentile) | 78–145 Hz |
| Speaking rate | 135–155 wpm |
| HNR | 12–16 dB |
| Jitter / shimmer | 0.8–1.5 % / 3–5 % |
| Integrated loudness | −16 LUFS ±1 on playback |
| Intelligibility | an STT model (the v6 STT) transcribes the test sentences with word error rate ≤ 5 % |
| Pronunciation | every lexicon entry in section 6 spoken correctly |
| Listening test (Andy) | "deep, raspy, well-spoken British male", natural, not a caricature, not reminiscent of a specific famous voice |

If listening and metrics disagree, Andy's ear wins.

— Samson
