// TV key probe (lazy, TV mode only: ?tvkeys or Settings > Layout toggle). Shows what the remote sends:
// key, code, keyCode, repeat per keydown / keyup, Media Session actions, and the CSS viewport + DPR.
// Passive listeners only: it never changes what a key does. Outside the zoomed <body>.
let box = null,
  list = null,
  head = null;
const lines = [];

function line(s) {
  lines.unshift(s);
  if (lines.length > 12) lines.pop();
  if (list) list.textContent = lines.join('\n');
}

const onKey = (e) => line(`${e.type === 'keydown' ? 'down' : 'up  '} key=${JSON.stringify(e.key)} code=${e.code || '-'} keyCode=${e.keyCode}${e.repeat ? ' repeat' : ''}`);

function size() {
  if (!head) return;
  const v = visualViewport;
  const ua = (navigator.userAgent.match(/ZappTV\/\S+/) || ['no ZappTV UA'])[0];
  head.textContent =
    `${innerWidth} x ${innerHeight} css px @ dpr ${devicePixelRatio}` +
    (v ? ` | visual ${Math.round(v.width)} x ${Math.round(v.height)}` : '') +
    ` | zoom ${getComputedStyle(document.documentElement).getPropertyValue('--tvzoom').trim() || '1'} | ${ua}`;
}

// Media keys may reach the page only as Media Session actions: log the ones the app handles
let wrapped = false;
function wrapMedia() {
  const ms = navigator.mediaSession;
  if (wrapped || !ms?.setActionHandler) return;
  wrapped = true;
  const set = ms.setActionHandler.bind(ms);
  ms.setActionHandler = (a, fn) =>
    set(
      a,
      fn &&
        ((d) => {
          line(`media ${a}${d?.seekOffset ? ' ' + d.seekOffset : ''}`);
          return fn(d);
        }),
    );
}

export function show() {
  wrapMedia();
  if (box) return;
  box = document.createElement('div');
  box.className = 'tvkeys';
  box.setAttribute('aria-hidden', 'true');
  head = document.createElement('b');
  list = document.createElement('pre');
  list.textContent = 'press keys on the remote';
  box.append(head, list);
  document.documentElement.appendChild(box);
  size();
  addEventListener('keydown', onKey, { capture: true, passive: true });
  addEventListener('keyup', onKey, { capture: true, passive: true });
  addEventListener('resize', size);
}

export function hide() {
  if (!box) return;
  removeEventListener('keydown', onKey, { capture: true });
  removeEventListener('keyup', onKey, { capture: true });
  removeEventListener('resize', size);
  box.remove();
  box = list = head = null;
}
