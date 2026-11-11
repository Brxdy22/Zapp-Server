// 12-hour time formatting in the browser's local timezone.
const parts = new Intl.DateTimeFormat([], { hour: 'numeric', minute: '2-digit', hour12: true });
const day = new Intl.DateTimeFormat([], { weekday: 'short' });

// formatToParts is slow and the guide asks for the same few hundred
// timestamps again on every render: memo by timestamp (pure, tz fixed).
const memo = new Map();
function split(t) {
  let v = memo.get(t);
  if (!v) {
    if (memo.size > 4000) memo.clear();
    memo.set(t, (v = split0(t)));
  }
  return v;
}

function split0(t) {
  let h = '';
  let m = '';
  let p = '';
  for (const x of parts.formatToParts(new Date(t))) {
    if (x.type === 'hour') h = x.value;
    else if (x.type === 'minute') m = x.value;
    else if (x.type === 'dayPeriod') p = x.value.toUpperCase().replace(/\./g, '');
  }
  return { hm: `${h}:${m}`, p };
}

function sameDay(a, b) {
  const x = new Date(a);
  const y = new Date(b);
  return x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate();
}

const dayPrefix = (t) => (sameDay(t, Date.now()) ? '' : day.format(new Date(t)) + ' ');

// "3:00 PM" (adds weekday when not today)
export function time(t) {
  const { hm, p } = split(t);
  return `${dayPrefix(t)}${hm} ${p}`;
}

// "3:00 – 4:30 PM", "11:30 AM – 12:30 PM", "Tue 11:00 PM – Wed 1:00 AM"
export function range(s, e) {
  const a = split(s);
  const b = split(e);
  const ds = dayPrefix(s);
  const de = sameDay(s, e) ? '' : dayPrefix(e);
  const left = a.p === b.p && !de ? `${ds}${a.hm}` : `${ds}${a.hm} ${a.p}`;
  return `${left} – ${de}${b.hm} ${b.p}`;
}
