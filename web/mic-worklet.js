// Hands the microphone signal over in blocks of 0.1 s.
registerProcessor("blocks", class extends AudioWorkletProcessor {
  constructor() { super(); this.block = new Float32Array(Math.round(sampleRate / 10)); this.n = 0; }
  process([input]) {
    const x = input[0]; if (!x) return true;
    for (const v of x) { this.block[this.n++] = v; if (this.n === this.block.length) { this.port.postMessage(this.block.slice()); this.n = 0; } }
    return true;
  }
});
