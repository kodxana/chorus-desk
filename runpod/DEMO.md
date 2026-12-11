# Chorus Desk Karaoke Demo

Turn a song into a karaoke track in your browser. Upload your audio, then sing along to the instrumental as each word lights up in time with the music.

## Start the demo

1. Select the private **Chorus Desk Karaoke** template (`ovted3t625`). [Runpod My Templates](https://console.runpod.io/user/templates)
2. Choose an NVIDIA GPU with 24 GB of VRAM. The template supports CUDA 13.0, 13.1, and 13.2 hosts and sets a 25 GB container disk and HTTP port `7860`.
3. Deploy the Pod. Once it’s ready, open **Connect → HTTP port 7860** to go straight to the demo. [Runpod HTTP port guide](https://docs.runpod.io/pods/configuration/expose-ports)

Anyone with the Pod link can use the demo by default. To require sign-in, set `CHORUS_DEMO_PASSWORD` in the Pod’s environment variables and use `chorus` as the username.

## Make a karaoke track

1. Select **Open song** or drop an MP3, WAV, FLAC, OGG, M4A, AAC, or WebM file onto the stage.
2. Keep the page open while the browser uploads the file in small chunks. The demo can process full songs and longer recordings, subject to the Pod’s available disk space.
3. Press play when the track is ready. Open **Vocals** for the vertical slider. Set it to **0%** for the instrumental, **100%** for the original mix, or anywhere between. You can adjust it while the track plays.
4. Follow the soft highlight as it sweeps across each word. Three dots animate through longer instrumental breaks and lead into the next line. A live spectrum and soft lighting follow the mix you hear. With reduced motion enabled, the stage effects and word lift turn off.
5. Open **Export** to save your results before closing the page.

| Button | What you get |
|---|---|
| **Download instrumental** | `instrumental.mp3`, the backing track used by the player |
| **Download timed lyrics** | `lyrics.json`, with each detected word and its start and end times in seconds |

## What powers the demo

1. **Mel-Band RoFormer Vocal Model** by Kimberley Jensen separates the original mix into two tracks, vocals and accompaniment. The accompaniment becomes the karaoke backing track. [Vocal separation model](https://huggingface.co/KimberleyJSN/melbandroformer)
2. The full **Cohere Transcribe 2** model by Cohere Labs transcribes the isolated vocal track. Word alignment estimates when each recognized word starts and ends, giving the browser the timings it uses to highlight lyrics. It’s a speech recognition model, so dense backing vocals, distortion, and heavily processed singing can affect the words and timing. [Transcription model card](https://huggingface.co/CohereLabs/cohere-transcribe-2.0)

Both models come bundled with the image and run on the Pod’s GPU. The demo prepares long recordings in sections and joins them into one backing track with continuous lyric timestamps. It clears the source and working files after processing. Playback and downloads remain available until one hour after the last request for the result. [Docker Hub image](https://hub.docker.com/r/madiator2011/chorus-desk-demo/tags) · [Model notices](THIRD_PARTY_NOTICES.md)
