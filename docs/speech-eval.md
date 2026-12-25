# Speech models for Talk

25 December 2026, on this laptop (Core i7-8565U, 4 cores, no graphics card).

20 made-up requests for this app ("Give the snare a gated reverb and sidechain the pad to the
kick"), read by the two US English voices in Windows, once clean and once with a room echo and
hiss 12 dB under the voice. Capitals, punctuation and ways of writing numbers and sharps don't count.
**These are computer voices: nobody's real voice or microphone has been measured.**

| Model | Licence | Wrong words, clean | Wrong words, noisy | Requests all right | Time for 4.4 s of speech |
| --- | --- | --- | --- | --- | --- |
| Cohere Transcribe 2, Q8 | Apache 2.0 | 0.0% | 3.0% | 37 of 40 | 3.6 s |
| Cohere Transcribe 2 Nano, Q8 | Apache 2.0 | 0.5% | 6.0% | 35 of 40 | 1.0 s |
| Parakeet Ultra, int8 | CC BY 4.0 | 1.0% | 10.9% | 31 of 40 | 0.7 s |
| Parakeet TDT 0.6B v2, int8 | CC BY 4.0 | 0.5% | 12.4% | 30 of 40 | 0.8 s |

40 requests can't separate models that are 2 requests apart, but Cohere's published English results
put Transcribe 2 ahead of Nano too (4.39% and 5.22% wrong words).

Talk uses Transcribe 2 for the words. It gives no times, so Parakeet v2 runs first to find the
hums. Together they took 3.4 s on average for the noisy requests, 5.3 s at most, and all 10 test
messages with a hum or a beatboxed beat in them were split correctly.

Nano is the one to try if 3 seconds feels slow. Its sherpa-onnx version gave no text with
sherpa-onnx 2.0.4; the numbers are from its GGUF version in llama.cpp.
