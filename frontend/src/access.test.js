// node --test frontend/src/access.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { ADMIN_SECTIONS, isAdmin, shows } from './access.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const admin = { enabled: true, user: { name: 'boss', level: 10, admin: true } };
const user = { enabled: true, user: { name: 'kid', level: 1, admin: false } };

test('admin rule: login off or unknown shows all, a non-admin loses the admin sections only', () => {
  assert.equal(isAdmin(null), true); // status unknown: server decides
  assert.equal(isAdmin({ enabled: false, user: null }), true); // LOGIN=off
  assert.equal(isAdmin(admin), true);
  assert.equal(isAdmin(user), false);
  assert.equal(isAdmin({ enabled: true, user: null }), false);
  for (const s of ADMIN_SECTIONS) {
    assert.equal(shows(admin, s), true, s);
    assert.equal(shows(user, s), false, s);
  }
  for (const s of ['player', 'layout', 'language', 'account']) assert.equal(shows(user, s), true, s);
});

test('Settings hides every admin section behind shows(who, ...)', () => {
  const s = src('./Settings.svelte');
  const gate = {
    profiles: "import('./ProfilesSettings.svelte')",
    providers: "import('./ProviderOrder.svelte')",
    epgoff: "import('./EpgOffset.svelte')",
    data: "act('reindex'",
    backup: '<StateIO />',
    devices: "import('./Devices.svelte')",
    dsync: "t('settings.dsync.title')",
  };
  for (const [sec, mark] of Object.entries(gate)) {
    const at = s.indexOf(mark, s.indexOf('</script>'));
    assert.ok(at > 0, mark);
    const open = s.lastIndexOf(`{#if shows(who, '${sec}')}`, at);
    assert.ok(open > 0, `${sec} not gated`);
    assert.ok(s.indexOf('{/if}', open) > at, `${sec} gate closes before ${mark}`);
  }
  assert.ok(!/\{#if shows\(who, '[a-z]+'\)\}\s*<AuthSettings/.test(s), 'Account (own sessions, sign out) stays for all');
  // 1.1-dev4 TV app card: admins, web only (not TV mode), never a kid profile; lazy chunk with its own strings
  assert.match(s, /\{#if shows\(who, 'tvapp'\) && !TV && !PR\.k\.kids\[PR\.active\]\}\{#await lazy\(import\('\.\/TvAppSettings\.svelte'\), 'tvapp'\)/);
  assert.ok(ADMIN_SECTIONS.includes('tvapp'));
  // Data: tmdb-refill and clear-posters inside the gate; the section and the two clear buttons outside it
  const body = s.slice(s.indexOf('</script>'));
  const dOpen = body.indexOf("{#if shows(who, 'data')}");
  const dClose = body.indexOf('{/if}', dOpen);
  for (const a of ["act('tmdb-refill'", "act('clear-posters'"]) {
    const at = body.indexOf(a);
    assert.ok(at > dOpen && at < dClose, `${a} not gated`);
  }
  assert.ok(body.indexOf("t('settings.data.title')") < dOpen, 'Data section shows for everyone');
  for (const a of ["act('clear-continue'", "act('clear-history'"]) {
    const at = body.indexOf(a);
    assert.ok(at > dClose, `${a} must stay open to every signed-in user`);
    assert.equal(body.lastIndexOf('{#if shows(', at), dOpen, `${a} behind another gate`);
  }
  // the Manage profiles links follow the same rule
  for (const f of ['./ProfileSwitch.svelte', './ProfilePicker.svelte'])
    assert.match(src(f), /\{#if shows\(who, 'profiles'\)[^}\n]*\}[^\n]*profiles\.manage/, f);
});

test('non-admin player prefs are not PUT to the shared server copy', () => {
  const s = src('./settings.svelte.js');
  assert.match(s, /!isAdmin\(who\)\) return;[^\n]*\n\s*fetch\('\/api\/settings', \{/);
});
