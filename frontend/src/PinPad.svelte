<script>
  // Household PIN pad (lazy chunk): 4-8 directions. TV remote / keyboard: the arrows type, OK (Enter) sends,
  // Back (Escape) takes one off, Back on an empty pad closes. Mouse / touch: the four arrow buttons, OK, ⌫.
  // Keys run in the window capture phase while open, so tvnav never moves focus and no player behind seeks.
  // check(pin) -> Promise<{ ok, wait, bad }>; the pad shows wrong-PIN / wait text and never keeps the PIN.
  // dev52 (TV): key repeat (a held arrow / OK) and an OK in the first GUARD ms after open (the OK that opened or
  // sent the pad before) are eaten, not typed; OK is never `disabled` (a focused button that gets disabled
  // drops the focus, and tvnav's watchdog then put it on the arrow above it); on close the focus goes back to
  // the button that opened the pad (or the first button of its [data-pin-home] box when that one was replaced).
  import { onMount, onDestroy, tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { step, entry, GLYPH, MAX, GUARD } from './pin-core.js';

  let { title = '', tkey = '', sub = '', confirm = false, check, onclose, refocus = true } = $props();
  let seq = $state('');
  let first = $state(''); // confirm mode: the first entry, waiting for the repeat
  let msg = $state('');
  let busy = $state(false);
  let until = $state(0);
  let now = $state(Date.now());
  let box;
  let okBtn = $state();
  let tm = 0;
  // the opener: focused when the pad is created (before onMount moves the focus to OK)
  const opener = typeof document !== 'undefined' ? document.activeElement : null;
  const home = opener?.closest?.('[data-pin-home]') || null;
  const born = performance.now();

  const waitS = $derived(Math.max(0, Math.ceil((until - now) / 1000)));

  function tickWait() {
    clearInterval(tm);
    tm = setInterval(() => {
      now = Date.now();
      if (now >= until) clearInterval(tm);
    }, 1000);
  }

  async function send() {
    if (busy || waitS) return;
    const c = entry(seq, first, confirm);
    if (c.act === 'none') return;
    first = c.first;
    seq = '';
    if (c.act !== 'send') return void (msg = t(c.act === 'again' ? 'kid.again' : 'kid.noMatch'));
    busy = true;
    const pin = c.pin;
    const a = await check(pin);
    busy = false;
    if (a?.ok) return onclose?.(true);
    first = '';
    if (a?.wait) {
      until = Date.now() + a.wait * 1000;
      now = Date.now();
      tickWait();
      msg = '';
    } else msg = a?.net ? t('common.unreachable') : a?.code === 'device' ? t('kid.tvOnly') : t('kid.wrong');
  }

  function press(key) {
    const r = step(seq, key);
    if (r.act === 'close') return onclose?.(false);
    seq = r.seq;
    if (r.act === 'add' || r.act === 'del') msg = msg && !first ? '' : msg;
    if (r.act === 'ok') send();
    return r.used;
  }

  function key(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    // a held key (repeat) or an OK right after open: eaten (tvnav / players never see it), never typed
    if (e.repeat || (isOk(e.key) && fresh())) {
      if (step('', e.key).used) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
      return;
    }
    // Enter on a pad button: let the button's click run (mouse / OK on a focused arrow button)
    if (e.key === 'Enter' && e.target?.closest?.('.pad button') && e.target !== okBtn) return;
    if (press(e.key)) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  }

  const isOk = (k) => k === 'Enter' || k === ' ';
  const fresh = () => performance.now() - born < GUARD;
  const usable = (el) => el?.isConnected && !el.disabled && !el.closest('[inert]') && el !== document.body;
  const focusEl = (el) => (window.zappTV?.focus || ((x) => x.focus({ preventScroll: true })))(el);
  // where the focus goes back to: the opener, else (re-rendered away: Set PIN -> Change PIN) its box's first button
  const backTo = () => (usable(opener) ? opener : home?.isConnected ? [...home.querySelectorAll('button, a[href], input, select')].find(usable) : null);
  function restore() {
    if (!refocus) return;
    const el = backTo();
    if (el && !el.closest('[aria-modal="true"], [data-nav-trap]')) focusEl(el); // now: the OK leaving the DOM never drops to <body>
    // next frame: the opener's box may have re-rendered (reload of the profiles answer); another pad (Change
    // PIN: old, then new) owns the focus by then and is left alone
    requestAnimationFrame(() => {
      const a = document.activeElement;
      if (a?.closest?.('[aria-modal="true"], [data-nav-trap]')) return;
      const b = backTo();
      if (b && a !== b) focusEl(b);
    });
  }

  onMount(async () => {
    addEventListener('keydown', key, true);
    await tick();
    (window.zappTV?.focus || ((x) => x?.focus()))(okBtn);
  });
  onDestroy(() => {
    removeEventListener('keydown', key, true);
    clearInterval(tm);
    restore();
  });
</script>

<div class="pinbg" role="presentation">
  <div class="pin" bind:this={box} role="dialog" aria-modal="true" aria-labelledby="pin-h" data-nav-trap>
    <h2 id="pin-h">{title || t('kid.' + tkey)}</h2>
    {#if sub}<p class="sub">{sub}</p>{/if}
    <div class="dots" aria-live="polite" aria-label={t('kid.entered', { n: seq.length })}>
      {#each Array(Math.max(4, seq.length)) as _, i (i)}<span class:on={i < seq.length}>{i < seq.length ? '•' : ''}</span>{/each}
    </div>
    <p class="msg" class:bad={!!msg && !first} role="status">
      {#if waitS}{t('kid.wait', { s: waitS })}{:else}{msg || t('kid.how', { max: MAX })}{/if}
    </p>
    <div class="pad">
      <span></span><button type="button" aria-label={t('kid.up')} onclick={() => press('ArrowUp')}>{GLYPH.U}</button><span></span>
      <button type="button" aria-label={t('kid.left')} onclick={() => press('ArrowLeft')}>{GLYPH.L}</button>
      <button type="button" class="ok" bind:this={okBtn} aria-disabled={busy || !!waitS} class:off={busy || !!waitS}
        onclick={() => !fresh() && press('Enter')}>{t('kid.ok')}</button>
      <button type="button" aria-label={t('kid.right')} onclick={() => press('ArrowRight')}>{GLYPH.R}</button>
      <button type="button" class="del" aria-label={t('kid.del')} onclick={() => press('Backspace')}>⌫</button><button type="button" aria-label={t('kid.down')} onclick={() => press('ArrowDown')}>{GLYPH.D}</button><button type="button" class="x" aria-label={t('common.close')} onclick={() => onclose?.(false)}>✕</button>
    </div>
  </div>
</div>

<style>
  .pinbg {
    position: fixed;
    inset: 0;
    z-index: 90;
    background: rgba(0, 0, 0, 0.6);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .pin {
    background: var(--surface, #1a1d22);
    color: var(--text, #e8eaed);
    border: 1px solid var(--border, #333);
    border-radius: 14px;
    padding: 18px 20px;
    width: min(340px, 100%);
    text-align: center;
    box-sizing: border-box;
  }
  h2 {
    margin: 0 0 4px;
    font-size: 1.1rem;
  }
  .sub,
  .msg {
    margin: 4px 0;
    font-size: 0.85rem;
    color: var(--muted, #9aa0a8);
    min-height: 1.2em;
  }
  .msg.bad {
    color: #ff8a80;
  }
  .dots {
    display: flex;
    justify-content: center;
    gap: 8px;
    margin: 10px 0 4px;
  }
  .dots span {
    width: 22px;
    height: 22px;
    border-radius: 50%;
    border: 2px solid var(--border, #444);
    line-height: 18px;
    font-size: 1.2rem;
  }
  .dots span.on {
    border-color: var(--accent, #3b82f6);
    background: var(--accent-soft, rgba(59, 130, 246, 0.2));
  }
  .pad {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
    margin-top: 10px;
  }
  .pad button {
    font: inherit;
    font-size: 1.4rem;
    padding: 10px 0;
    border-radius: 10px;
    border: 1px solid var(--border, #444);
    background: var(--block, #24272d);
    color: inherit;
    cursor: pointer;
  }
  .pad .ok {
    background: var(--accent, #3b82f6);
    border-color: var(--accent, #3b82f6);
    color: var(--on-accent, #fff);
    font-size: 1rem;
    font-weight: 700;
  }
  .pad .del,
  .pad .x {
    font-size: 1rem;
  }
  .pad button.off,
  .pad button:disabled {
    opacity: 0.5;
  }
</style>
