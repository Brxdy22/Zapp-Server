<script>
  // Household PIN pad (lazy chunk): 4-8 directions. TV remote / keyboard: the arrows type, OK (Enter) sends,
  // Back (Escape) takes one off, Back on an empty pad closes. Mouse / touch: the four arrow buttons, OK, ⌫.
  // Keys run in the window capture phase while open, so tvnav never moves focus and no player behind seeks.
  // check(pin) -> Promise<{ ok, wait, bad }>; the pad shows wrong-PIN / wait text and never keeps the PIN.
  import { onMount, onDestroy, tick } from 'svelte';
  import { t } from './i18n.svelte.js';
  import { step, valid, GLYPH, MAX } from './pin-core.js';

  let { title = '', tkey = '', sub = '', confirm = false, check, onclose } = $props();
  let seq = $state('');
  let first = $state(''); // confirm mode: the first entry, waiting for the repeat
  let msg = $state('');
  let busy = $state(false);
  let until = $state(0);
  let now = $state(Date.now());
  let box;
  let okBtn = $state();
  let tm = 0;

  const waitS = $derived(Math.max(0, Math.ceil((until - now) / 1000)));

  function tickWait() {
    clearInterval(tm);
    tm = setInterval(() => {
      now = Date.now();
      if (now >= until) clearInterval(tm);
    }, 1000);
  }

  async function send() {
    if (busy || waitS || !valid(seq)) return;
    if (confirm && !first) {
      first = seq;
      seq = '';
      msg = t('kid.again');
      return;
    }
    if (confirm && first !== seq) {
      first = '';
      seq = '';
      msg = t('kid.noMatch');
      return;
    }
    busy = true;
    const pin = seq;
    seq = '';
    const a = await check(pin);
    busy = false;
    if (a?.ok) return onclose?.(true);
    first = '';
    if (a?.wait) {
      until = Date.now() + a.wait * 1000;
      now = Date.now();
      tickWait();
      msg = '';
    } else msg = a?.net ? t('common.unreachable') : t('kid.wrong');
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
    // Enter on a pad button: let the button's click run (mouse / OK on a focused arrow button)
    if (e.key === 'Enter' && e.target?.closest?.('.pad button') && e.target !== okBtn) return;
    if (press(e.key)) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  }

  onMount(async () => {
    addEventListener('keydown', key, true);
    await tick();
    (window.zappTV?.focus || ((x) => x?.focus()))(okBtn);
  });
  onDestroy(() => {
    removeEventListener('keydown', key, true);
    clearInterval(tm);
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
      <button type="button" class="ok" bind:this={okBtn} disabled={busy || !!waitS} onclick={() => press('Enter')}>{t('kid.ok')}</button>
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
  .pad button:disabled {
    opacity: 0.5;
  }
</style>
