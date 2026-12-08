// AudioWorklet: forwards microphone samples (Float32, context rate) to the main thread
// while recording. Downsampling to 16 kHz and WAV encoding happen in app.js on release.
class RecorderProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.recording = false;
    this.port.onmessage = (e) => { this.recording = e.data === "start"; };
  }
  process(inputs) {
    const input = inputs[0];
    if (this.recording && input && input[0]) {
      this.port.postMessage(input[0].slice(0));
    }
    return true;
  }
}
registerProcessor("recorder-processor", RecorderProcessor);
