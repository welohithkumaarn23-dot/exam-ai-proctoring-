/**
 * ProctorAI Real-Time Voice Alert Queue Service
 * - Preloads all 7 real neural English MP3 files from /static/audio/
 * - Maintains strict FIFO non-overlapping audio playback queue
 * - Supports configurable volume & playback rate
 * - Prevents duplicate back-to-back spam
 * - Sends confirmation callback when audio actually finishes playing
 */

class VoiceAlertService {
  constructor(options = {}) {
    this.enabled = options.enabled !== false;
    this.volume = Math.max(0.1, Math.min(1.0, Number(options.volume ?? 0.9)));
    this.speed = Math.max(0.75, Math.min(1.5, Number(options.speed ?? 1.0)));
    this.onStatusChange = options.onStatusChange || (() => {});
    this.onPlayed = options.onPlayed || (() => {});
    this.preloaded = {};
    this.queue = [];
    this.isPlaying = false;
    this.lastPlayedAt = {};
    this.minRepeatMs = 5000;

    this.files = [
      'look_straight.mp3',
      'mobile_detected.mp3',
      'multiple_persons.mp3',
      'face_missing.mp3',
      'face_mismatch.mp3',
      'second_warning.mp3',
      'final_warning.mp3',
    ];
    this.preloadAll();
  }

  preloadAll() {
    this.files.forEach((file) => {
      const audio = new Audio(`/static/audio/${file}`);
      audio.preload = 'auto';
      audio.volume = this.volume;
      audio.playbackRate = this.speed;
      this.preloaded[file] = audio;
    });
  }

  setEnabled(val) {
    this.enabled = Boolean(val);
    this.onStatusChange(this.enabled ? 'Ready' : 'Muted', null);
  }

  setVolume(val) {
    this.volume = Math.max(0.1, Math.min(1.0, Number(val)));
    Object.values(this.preloaded).forEach((a) => (a.volume = this.volume));
  }

  setSpeed(val) {
    this.speed = Math.max(0.75, Math.min(1.5, Number(val)));
    Object.values(this.preloaded).forEach((a) => (a.playbackRate = this.speed));
  }

  enqueue(items, violationId = null) {
    if (!this.enabled || !Array.isArray(items) || items.length === 0) {
      return;
    }
    const now = Date.now();
    items.forEach((item, idx) => {
      const file = item.file;
      if (!file) return;
      // Avoid repeating the exact same file within minRepeatMs
      const last = this.lastPlayedAt[file] || 0;
      if (now - last < this.minRepeatMs && idx === 0) {
        return;
      }
      // Avoid stacking duplicates already in queue
      if (this.queue.some((q) => q.file === file)) {
        return;
      }
      this.queue.push({
        file,
        url: item.url || `/static/audio/${file}`,
        message: item.message || '',
        violationId: idx === 0 ? violationId : null,
      });
    });
    this._processQueue();
  }

  async playTest(file = 'look_straight.mp3') {
    const audio = new Audio(`/static/audio/${file}`);
    audio.volume = this.volume;
    audio.playbackRate = this.speed;
    this.onStatusChange('Playing test alert...', file);
    try {
      await audio.play();
      await new Promise((resolve) => {
        audio.onended = resolve;
        audio.onerror = resolve;
      });
      this.onStatusChange('Audio verified', null);
      return true;
    } catch (err) {
      this.onStatusChange('Blocked by browser — click to allow', null);
      return false;
    }
  }

  async _processQueue() {
    if (this.isPlaying || this.queue.length === 0) return;
    this.isPlaying = true;
    const item = this.queue.shift();
    this.lastPlayedAt[item.file] = Date.now();
    this.onStatusChange(`Speaking warning (${item.file.replace('.mp3', '').replaceAll('_', ' ')})`, item.message);

    let playedOk = false;
    try {
      const base = this.preloaded[item.file];
      const audio = base ? base.cloneNode(true) : new Audio(item.url);
      audio.volume = this.volume;
      audio.playbackRate = this.speed;
      await audio.play();
      await new Promise((resolve) => {
        audio.onended = () => {
          playedOk = true;
          resolve();
        };
        audio.onerror = resolve;
        setTimeout(resolve, 14000);
      });
    } catch (err) {
      // Honest reporting: do NOT claim audio played if browser blocked playback
      playedOk = false;
      this.onStatusChange('Audio playback blocked — interact with page', item.message);
    }

    if (item.violationId && playedOk) {
      this.onPlayed(item.violationId, true);
    }

    this.isPlaying = false;
    if (this.queue.length > 0) {
      setTimeout(() => this._processQueue(), 350);
    } else if (playedOk) {
      this.onStatusChange('Monitoring active', item.message);
    }
  }
}

window.VoiceAlertService = VoiceAlertService;
