// TV mode flag: index.html sets html.tv before paint (Android TV app UA ZappTV/<ver>, ?tv=1 or localStorage zapp.tv=1).
export const TV = typeof document !== 'undefined' && document.documentElement.classList.contains('tv');
