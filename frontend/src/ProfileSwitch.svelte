<script>
  // Profile switcher at the foot of the nav (bottom bar on phones): the active profile's avatar; click opens a
  // small menu (other profiles, Manage profiles, Sign out). Hidden with a single profile. No requests: main.js loaded P.
  import { tick } from 'svelte';
  import { P, current, initial, switchTo, needsPin, kidOf } from './profiles.svelte.js';
  import { who, signOut } from './session.js';
  import { shows } from './access.js';
  import { enterKey, menuKey } from './psnav.js';
  // i18n (English catalogue) is not in the main bundle: loaded here only when the switcher shows
  let t = $state((k, v) => (k === 'profiles.switchTitle' ? v.name : ''));
  $effect(() => {
    if (P.list.length > 1) import('./i18n.svelte.js').then((m) => (t = m.t));
  });

  let open = $state(false);
  let pinFor = $state(null); // profile id waiting for the PIN (leaving a kid profile)
  let Pad = $state(null);
  async function pick(p) {
    if (!needsPin()) {
      const a = await switchTo(p.id);
      // refused with bad_pin: a PIN was set since this page loaded (kid profile): ask for it below
      if (a.ok || !a.bad || !kidOf()) return a;
    }
    root?.querySelector('.me')?.focus({ preventScroll: true }); // before the menu item goes: the pad comes back here
    open = false;
    const [M, I] = await Promise.all([import('./PinPad.svelte'), import('./i18n.svelte.js')]);
    await I.need('kid');
    Pad = M.default;
    pinFor = p.id;
  }
  let root = $state();
  // D-pad / arrows (psnav.js): the arrow toward the menu enters it, Up / Down walk it, the opposite arrow closes it
  async function toggle(e) {
    open = !open;
    if (!open || e.detail !== 0) return; // a mouse / touch click leaves the focus on the avatar
    await tick(); // keyboard / TV OK: the focus goes into the menu, like any menu
    focusItem(root?.querySelectorAll('.menu [role="menuitem"]')[0]);
  }
  const focusItem = (el) => el && (window.zappTV?.focus || ((x) => x.focus()))(el);
  function navKey(e) {
    if (!open || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.defaultPrevented) return;
    const me = root.querySelector('.me'),
      menu = root.querySelector('.menu');
    if (!me || !menu) return;
    const items = [...menu.querySelectorAll('[role="menuitem"]')];
    const r = menuKey(e.key, items.indexOf(document.activeElement), items.length, enterKey(me.getBoundingClientRect(), menu.getBoundingClientRect()));
    if (!r.used) return;
    e.preventDefault(); // tvnav (last window listener) skips a used key
    if (r.to === -1) {
      open = false;
      focusItem(me);
    } else if (r.to != null) focusItem(items[r.to]);
  }
  const me = $derived(current());
  const others = $derived(P.list.filter((p) => p.id !== P.active));

  $effect(() => {
    if (!open) return;
    const off = (e) => {
      if (!root.contains(e.target)) open = false;
    };
    const esc = (e) => {
      // only while open, and used up (preventDefault): the TV Back key (tvnav.js) then stops here
      if (e.key === 'Escape' && open) {
        e.preventDefault();
        open = false;
        root.querySelector('.me')?.focus();
      }
    };
    addEventListener('pointerdown', off, true);
    addEventListener('keydown', esc);
    return () => (removeEventListener('pointerdown', off, true), removeEventListener('keydown', esc));
  });
</script>

{#if pinFor != null && Pad}
  <Pad tkey="leaveTitle" check={(pin) => switchTo(pinFor, pin)}
    onclose={() => ((pinFor = null), root?.querySelector('.me')?.focus())} />
{/if}
{#if P.list.length > 1 && me}
  <!-- svelte-ignore a11y_no_static_element_interactions (arrow keys of the menu inside; the buttons are the controls) -->
  <div class="ps" bind:this={root} onkeydown={navKey}>
    <button class="me" aria-haspopup="menu" aria-expanded={open} title={t('profiles.switchTitle', { name: me.name })}
      aria-label={t('profiles.switchTitle', { name: me.name })} onclick={toggle}>
      <span class="av" style:background={me.color}>{me.emoji || initial(me)}</span>
      <span class="nm">{me.name}</span>
    </button>
    {#if open}
      <div class="menu" role="menu">
        {#each others as p (p.id)}
          <button role="menuitem" onclick={() => pick(p)}>
            <span class="av sm" style:background={p.color}>{p.emoji || initial(p)}</span>{p.name}
          </button>
        {/each}
        {#if shows(who, 'profiles') && !P.device && !P.k.kids[P.active]}<a role="menuitem" href="#/settings" onclick={() => (open = false)}>{t('profiles.manage')}</a>{/if}
        {#if who.enabled && who.user}
          <button role="menuitem" onclick={signOut}>{t('login.signOut')}</button>
        {/if}
      </div>
    {/if}
  </div>
{/if}

<style>
  .ps {
    position: relative;
    display: flex;
    justify-content: center;
  }
  .me {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 3px;
    padding: 6px 2px;
    width: 100%;
    background: none;
    border: 0;
    border-radius: 10px;
    color: var(--muted);
    font: inherit;
    font-size: 0.7rem;
    cursor: pointer;
  }
  .me:hover {
    background: var(--hover);
    color: var(--text);
  }
  .av {
    width: 28px;
    height: 28px;
    border-radius: 7px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex: none;
    color: #fff;
    font-weight: 700;
    font-size: 0.9rem;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
  }
  .av.sm {
    width: 24px;
    height: 24px;
    font-size: 0.8rem;
  }
  .nm {
    max-width: 72px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .menu {
    position: absolute;
    left: calc(100% + 6px);
    bottom: 0;
    z-index: 60;
    min-width: 180px;
    max-width: min(260px, calc(100vw - 24px));
    padding: 6px;
    display: flex;
    flex-direction: column;
    gap: 2px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
  }
  .menu button,
  .menu a {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px;
    background: none;
    border: 0;
    border-radius: 8px;
    color: var(--text);
    font: inherit;
    font-size: 0.9rem;
    text-align: left;
    text-decoration: none;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .menu a {
    color: var(--muted);
    border-top: 1px solid var(--border);
    border-radius: 0 0 8px 8px;
    margin-top: 2px;
  }
  .menu button:hover,
  .menu a:hover {
    background: var(--hover);
  }
  @media (max-width: 700px) {
    .ps {
      flex: 1;
      min-width: 0;
    }
    .me {
      padding: 4px 2px;
      font-size: 0.65rem;
    }
    .av {
      width: 22px;
      height: 22px;
      font-size: 0.75rem;
    }
    .nm {
      max-width: 56px;
    }
    .menu {
      left: auto;
      right: 0;
      bottom: calc(100% + 6px);
    }
  }
</style>
