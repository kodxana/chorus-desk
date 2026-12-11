# Chorus Desk Karaoke for Runpod

Chorus Desk is a browser karaoke demo with an adjustable vocal mix and word-timed lyrics. The image bundles Mel-Band RoFormer for vocal separation and the full Cohere Transcribe 2 model for lyric transcription and timing.

Deploy the private **Chorus Desk Karaoke** Pod template (`ovted3t625`) and open HTTP port `7860`. The template uses `madiator2011/chorus-desk-demo:0.4.0`. [Demo setup](runpod/DEMO.md) · [Docker Hub](https://hub.docker.com/r/madiator2011/chorus-desk-demo/tags)

## Build the image

Run Docker from the repository root. The build downloads both models and includes their weights in the image.

```bash
docker build --platform linux/amd64 -f runpod/Dockerfile --target demo -t chorus-desk-demo:0.4.0 .
```

[Standalone Cohere Transcribe 2 worker](https://github.com/kodxana/cohere-transcribe-2-worker)

## License

The source code is available under the MIT License. [MIT License](LICENSE) · [Bundled model notices](runpod/THIRD_PARTY_NOTICES.md)
