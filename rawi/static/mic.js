class Mic extends AudioWorkletProcessor {
  buf = new Int16Array(1600); n = 0; // 100 ms
  process([input]) {
    for (const v of input[0] || []) {
      this.buf[this.n++] = Math.max(-1, Math.min(1, v)) * 32767;
      if (this.n === 1600) { this.port.postMessage(this.buf.slice().buffer); this.n = 0; }
    }
    return true;
  }
}
registerProcessor('mic', Mic);
