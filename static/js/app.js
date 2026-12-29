/**
 * ProctorAI Core UI Utilities
 * CSRF fetch helper, toast notifications, responsive sidebar, password toggle & strength meter, animated counters.
 */

window.ProctorUI = (function () {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  async function apiFetch(url, options = {}) {
    const headers = Object.assign(
      {
        'X-CSRFToken': getCsrfToken(),
      },
      options.headers || {}
    );
    if (options.body && !(options.body instanceof FormData) && !headers['Content-Type']) {
      headers['Content-Type'] = 'application/json';
    }
    const resp = await fetch(url, Object.assign({}, options, { headers, credentials: 'same-origin' }));
    const isJson = (resp.headers.get('content-type') || '').includes('application/json');
    const data = isJson ? await resp.json() : await resp.text();
    return { ok: resp.ok, status: resp.status, data };
  }

  function showToast(title, message, severity = 'info', duration = 5000) {
    let container = document.getElementById('proctor-toast-container');
    if (!container) {
      container = document.createElement('div');
      container.id = 'proctor-toast-container';
      container.className = 'proctor-toast-container';
      document.body.appendChild(container);
    }
    const toast = document.createElement('div');
    toast.className = `proctor-toast severity-${severity}`;
    const iconMap = {
      critical: 'bi-shield-exclamation text-danger',
      repeated: 'bi-exclamation-triangle-fill text-warning',
      warning: 'bi-exclamation-circle-fill text-warning',
      success: 'bi-check-circle-fill text-success',
      info: 'bi-info-circle-fill text-info',
    };
    toast.innerHTML = `
      <div class="d-flex align-items-start gap-2">
        <i class="bi ${iconMap[severity] || iconMap.info} fs-5 mt-1"></i>
        <div class="flex-grow-1">
          <div class="fw-bold small">${escapeHtml(title)}</div>
          <div class="small text-white-50 mt-1">${escapeHtml(message)}</div>
        </div>
        <button type="button" class="btn-close btn-close-white btn-sm" aria-label="Close"></button>
      </div>`;
    toast.querySelector('.btn-close').addEventListener('click', () => toast.remove());
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transition = 'opacity 0.25s ease';
      setTimeout(() => toast.remove(), 260);
    }, duration);
  }

  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function initSidebar() {
    const toggle = document.getElementById('sidebarToggle');
    const sidebar = document.getElementById('appSidebar');
    const backdrop = document.getElementById('sidebarBackdrop');
    if (!toggle || !sidebar || !backdrop) return;
    const close = () => {
      sidebar.classList.remove('open');
      backdrop.classList.remove('open');
    };
    toggle.addEventListener('click', () => {
      sidebar.classList.toggle('open');
      backdrop.classList.toggle('open');
    });
    backdrop.addEventListener('click', close);
  }

  function initPasswordToggles() {
    document.querySelectorAll('[data-toggle-password]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = document.getElementById(btn.getAttribute('data-toggle-password'));
        if (!target) return;
        const isPwd = target.type === 'password';
        target.type = isPwd ? 'text' : 'password';
        const icon = btn.querySelector('i');
        if (icon) {
          icon.className = isPwd ? 'bi bi-eye-slash' : 'bi bi-eye';
        }
      });
    });
  }

  function initPasswordStrength() {
    const input = document.getElementById('regPassword');
    const fill = document.getElementById('pwStrengthFill');
    const label = document.getElementById('pwStrengthLabel');
    if (!input || !fill || !label) return;
    input.addEventListener('input', () => {
      const v = input.value || '';
      let score = 0;
      if (v.length >= 8) score += 25;
      if (/[A-Z]/.test(v)) score += 25;
      if (/[a-z]/.test(v)) score += 15;
      if (/[0-9]/.test(v)) score += 20;
      if (/[^A-Za-z0-9]/.test(v)) score += 15;
      score = Math.min(100, score);
      fill.style.width = `${score}%`;
      if (score < 40) {
        fill.style.background = '#ef4444';
        label.textContent = 'Weak';
        label.className = 'small text-danger fw-semibold';
      } else if (score < 75) {
        fill.style.background = '#f59e0b';
        label.textContent = 'Fair — add uppercase, numbers & symbols';
        label.className = 'small text-warning fw-semibold';
      } else {
        fill.style.background = '#10b981';
        label.textContent = 'Strong password';
        label.className = 'small text-success fw-semibold';
      }
    });
  }

  function initAnimatedCounters() {
    document.querySelectorAll('[data-count-to]').forEach((el) => {
      const rawTarget = el.getAttribute('data-count-to');
      const target = parseFloat(rawTarget);
      if (Number.isNaN(target)) return;
      const isDecimal = rawTarget.includes('.');
      const suffix = el.getAttribute('data-suffix') || '';
      const duration = 650;
      const start = performance.now();
      const step = (now) => {
        const p = Math.min(1, (now - start) / duration);
        const eased = 1 - Math.pow(1 - p, 3);
        const val = target * eased;
        el.textContent = (isDecimal ? val.toFixed(1) : Math.round(val).toLocaleString()) + suffix;
        if (p < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    initSidebar();
    initPasswordToggles();
    initPasswordStrength();
    initAnimatedCounters();
  });

  return { getCsrfToken, apiFetch, showToast, escapeHtml };
})();
