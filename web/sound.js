// Microphone as a measuring instrument: level, main tone and spectrum every 0.1 s. Knows nothing about the page.
export const STEP = 0.1, MARGIN = 10, FLOOR = -120;  // s, dB above the background that count as sound, dBFS
const N = 8192, HANN = Float32Array.from({ length: N }, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / N));
const COS = new Float64Array(N / 2), SIN = new Float64Array(N / 2), FLIP = new Uint16Array(N);
for (let i = 0; i < N / 2; i++) { COS[i] = Math.cos(2 * Math.PI * i / N); SIN[i] = -Math.sin(2 * Math.PI * i / N); }
for (let i = 0, bits = Math.log2(N); i < N; i++) { let r = 0; for (let b = 0; b < bits; b++) if (i >> b & 1) r |= 1 << (bits - 1 - b); FLIP[i] = r; }
const re = new Float64Array(N), im = new Float64Array(N);

// The last N samples as amplitude in dB, one value per bin of rate / N Hz
export function spectrumOf(x) {
  let mean = 0; for (let i = 0; i < N; i++) mean += x[i]; mean /= N;
  for (let i = 0; i < N; i++) { re[FLIP[i]] = (x[i] - mean) * HANN[i]; im[i] = 0; }
  for (let size = 2; size <= N; size *= 2) for (let s = 0, half = size / 2, hop = N / size; s < N; s += size) for (let k = 0; k < half; k++) {
    const a = s + k, b = a + half, c = COS[k * hop], d = SIN[k * hop], r = re[b] * c - im[b] * d, q = re[b] * d + im[b] * c;
    re[b] = re[a] - r; im[b] = im[a] - q; re[a] += r; im[a] += q;
  }
  const out = new Float32Array(N / 2);
  for (let i = 0; i < N / 2; i++) out[i] = 20 * Math.log10(Math.max(Math.hypot(re[i], im[i]) * 4 / N, 1e-6));
  return out;
}
export function levelOf(x) {
  let mean = 0, sum = 0; for (const v of x) mean += v; mean /= x.length;
  for (const v of x) sum += (v - mean) ** 2;
  return Math.max(FLOOR, 10 * Math.log10(sum / x.length + 1e-12));
}
export function toneOf(spectrum, rate) {
  const low = Math.ceil(60 * N / rate), high = Math.min(N / 2 - 1, Math.floor(12000 * N / rate)); let top = low;
  for (let i = low; i < high; i++) if (spectrum[i] > spectrum[top]) top = i;
  const [a, b, c] = [spectrum[top - 1], spectrum[top], spectrum[top + 1]], bend = a - 2 * b + c;
  return (top + (bend ? Math.max(-0.5, Math.min(0.5, 0.5 * (a - c) / bend)) : 0)) * rate / N;
}
export const quantile = (list, q) => { const s = [...list].sort((a, b) => a - b); return s.length ? s[Math.floor((s.length - 1) * q)] : null; };

export class Microphone {
  // Calls `heard` every 0.1 s with { t, level, tone, spectrum, samples, clipped } until close().
  async open(device, heard, lost) {
    // Without the filters for speech, or the browser would remove exactly the sound we want to measure.
    const audio = { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1, ...(device && { deviceId: { exact: device } }) };
    const stream = await navigator.mediaDevices.getUserMedia({ audio });
    this.stream = stream;
    if (this.closed) return this.close();
    const track = stream.getAudioTracks()[0]; this.name = track.label; this.device = track.getSettings().deviceId;
    track.onended = () => { this.close(); lost("The microphone was disconnected"); };
    const context = this.context = new AudioContext();
    this.rate = context.sampleRate;
    await context.audioWorklet.addModule("mic-worklet.js");
    if (this.closed) return;
    const node = new AudioWorkletNode(context, "blocks", { numberOfOutputs: 1 }), ring = new Float32Array(N);
    let blocks = 0, zero = Infinity;
    node.port.onmessage = ({ data }) => {
      if (this.closed) return;
      // The first second finds the offset between the audio clock and the computer clock, then it stays.
      blocks++; if (blocks <= 10) zero = Math.min(zero, Date.now() / 1000 - blocks * STEP);
      ring.copyWithin(0, data.length); ring.set(data, N - data.length);
      const spectrum = spectrumOf(ring); let clipped = false; for (const v of data) if (Math.abs(v) > 0.99) { clipped = true; break; }
      heard({ t: zero + (blocks - 1) * STEP, level: levelOf(data), tone: toneOf(spectrum, this.rate), spectrum, samples: data, clipped });
    };
    context.createMediaStreamSource(stream).connect(node); node.connect(context.destination);  // stays silent, the connection only keeps it running
    if (context.state === "suspended") await context.resume();
  }
  close() { this.closed = true; this.stream?.getTracks().forEach((t) => t.stop()); if (this.context && this.context.state !== "closed") this.context.close(); }
}

export function pcm16(blocks) {
  const out = new Int16Array(blocks.reduce((n, b) => n + b.length, 0)); let i = 0;
  for (const b of blocks) for (const v of b) out[i++] = Math.max(-32768, Math.min(32767, Math.round(v * 32768)));
  return out;
}
// For listening only: measuring microphones record quietly, so the loud parts are raised to a normal volume. At most 40 dB.
export function louder(ints) {
  const step = Math.max(1, Math.floor(ints.length / 200000)), sample = []; for (let i = 0; i < ints.length; i += step) sample.push(Math.abs(ints[i]));
  const loud = quantile(sample, 0.999) || 0, gain = loud ? Math.max(1, Math.min(100, 0.6 * 32767 / loud)) : 1;
  return { gain, ints: Int16Array.from(ints, (v) => Math.max(-32768, Math.min(32767, Math.round(v * gain)))) };
}
export async function louderWav(blob) {
  const buffer = await blob.arrayBuffer(), l = louder(new Int16Array(buffer, 44));
  return { gain: l.gain, blob: wav(l.ints, new DataView(buffer).getUint32(24, true)) };
}
export async function playTone(hz = 880, seconds = 1) {
  const c = new AudioContext(), o = c.createOscillator(), g = c.createGain(); await c.resume();
  o.frequency.value = hz; g.gain.setValueAtTime(0, c.currentTime); g.gain.linearRampToValueAtTime(0.3, c.currentTime + 0.05); g.gain.setValueAtTime(0.3, c.currentTime + seconds - 0.05); g.gain.linearRampToValueAtTime(0, c.currentTime + seconds);
  o.connect(g).connect(c.destination); o.start(); o.stop(c.currentTime + seconds); await new Promise((r) => { o.onended = r; }); c.close();
}
export function base64(ints) {
  const bytes = new Uint8Array(ints.buffer); let s = "";
  for (let i = 0; i < bytes.length; i += 8192) s += String.fromCharCode(...bytes.subarray(i, i + 8192));
  return btoa(s);
}
export function wav(ints, rate) {
  const head = new DataView(new ArrayBuffer(44)), text = (at, s) => [...s].forEach((c, i) => head.setUint8(at + i, c.charCodeAt(0))), size = ints.length * 2;
  text(0, "RIFF"); head.setUint32(4, 36 + size, true); text(8, "WAVEfmt "); head.setUint32(16, 16, true); head.setUint16(20, 1, true); head.setUint16(22, 1, true);
  head.setUint32(24, rate, true); head.setUint32(28, rate * 2, true); head.setUint16(32, 2, true); head.setUint16(34, 16, true); text(36, "data"); head.setUint32(40, size, true);
  return new Blob([head, ints], { type: "audio/wav" });
}

// Picture of the sound: time to the right, tone upwards (100 Hz to 12 kHz, logarithmic), darker is louder
const LOW = 100, HIGH = 12000, SHADE = [[255, 255, 255], [201, 225, 246], [98, 160, 217], [15, 108, 189], [8, 45, 84]];
export const heightOf = (hz) => 1 - Math.log(hz / LOW) / Math.log(HIGH / LOW);
export function column(canvas, x, spectrum, rate, background) {
  const g = canvas.getContext("2d"), H = canvas.height, img = g.createImageData(1, H);
  for (let y = 0; y < H; y++) {
    const at = (p) => LOW * (HIGH / LOW) ** (1 - p / H) * N / rate, from = Math.max(1, Math.floor(at(y + 1))), to = Math.min(N / 2 - 1, Math.max(from, Math.floor(at(y))));
    let db = -200; for (let i = from; i <= to; i++) db = Math.max(db, spectrum[i]);
    // Single tones stand far above the level of the noise around them, so the scale starts below the background.
    const v = Math.max(0, Math.min(0.999, (db - (background ?? -70) + 5) / 50)) * (SHADE.length - 1), k = Math.floor(v), f = v - k;
    for (let c = 0; c < 3; c++) img.data[y * 4 + c] = SHADE[k][c] + (SHADE[k + 1][c] - SHADE[k][c]) * f;
    img.data[y * 4 + 3] = 255;
  }
  g.putImageData(img, x, 0);
}
export async function drawWav(canvas, blob, background) {
  const buffer = await blob.arrayBuffer(), rate = new DataView(buffer).getUint32(24, true), ints = new Int16Array(buffer, 44), x = new Float32Array(N);
  for (let c = 0; c < canvas.width; c++) {
    if (c % 60 === 59) await new Promise((r) => setTimeout(r));  // the page stays usable
    const end = Math.round((c + 1) / canvas.width * ints.length);
    for (let i = 0; i < N; i++) { const k = end - N + i; x[i] = k < 0 ? 0 : ints[k] / 32768; }
    column(canvas, c, spectrumOf(x), rate, background);
  }
  return ints.length / rate;
}
