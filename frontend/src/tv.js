// TV mode flag: index.html sets html.tv before paint (Android TV app UA ZappTV/<ver>, ?tv=1 or localStorage zapp.tv=1).
export const TV = typeof document !== 'undefined' && document.documentElement.classList.contains('tv');

// TV scale: CSS zoom on <body> (tv.css, --tvzoom). getBoundingClientRect / clientX / innerWidth are screen px,
// style px (left/top/width of fixed boxes, scrollLeft) are screen px / zoom. Desktop: always 1.
export const zoom = () => (TV && +document.documentElement.style.getPropertyValue('--tvzoom')) || 1;
/** A rect in style px (divided by the TV zoom); the same rect on a desktop. */
export function unzoom(r, z = zoom()) {
  if (z === 1) return r;
  return { left: r.left / z, top: r.top / z, right: r.right / z, bottom: r.bottom / z, width: r.width / z, height: r.height / z, x: r.x / z, y: r.y / z };
}
